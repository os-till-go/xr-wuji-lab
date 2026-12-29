"""Offline coordinate diagnostics only. No IK, policy loading or control output."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

STATS = "be94ec38c89525ef2b7791b61c73d464e35cd64efa919d76fcccd7cffaa0abc9"
EMBODIMENT = "xdof_bimanual_chunk_rel_eef_rot6d_measured_anchor"


def rotation(xyzw):
    q = np.asarray(xyzw, dtype=np.float64)
    if q.shape != (4,) or not np.isclose(q @ q, 1., atol=1e-5):
        raise ValueError("expected a normalized xyzw quaternion")
    x, y, z, w = q / np.linalg.norm(q)
    skew = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    return np.eye(3) + 2 * (w * skew + skew @ skew)


def rot6d(columns):
    first, second = np.asarray(columns, dtype=np.float64).reshape(2, 3)
    normal = np.cross(first, second)
    if not np.isfinite(normal).all() or np.linalg.norm(normal) < 1e-10:
        raise ValueError("degenerate rotation columns")
    x = first / np.linalg.norm(first)
    z = normal / np.linalg.norm(normal)
    return np.column_stack((x, np.cross(z, x), z))


def measured(row):
    """Hypothetical identity extrinsics, for detecting distribution mismatch only."""
    values = []
    for side in ("left", "right"):
        arm = row["measured"][side]
        pose = arm["end_pose"]
        if (arm["reference_frame"] != "world" or len(pose) != 7 or not np.isfinite(pose).all()
                or not 0 <= arm["gripper"] <= 1):
            raise ValueError("invalid simulation measurement")
        values.extend([*pose[:3], *rotation(pose[3:])[:, :2].T.flatten(), 1 - arm["gripper"]])
    return np.array(values)


def inspect(folder, stats):
    data = stats.read_bytes()
    if hashlib.sha256(data).hexdigest() != STATS:
        raise ValueError("unexpected Ora normalization")
    limits = json.loads(data)[EMBODIMENT]["state"]
    frames = sorted(folder.glob("frame-*.json"), key=lambda p: int(p.stem.split("-")[1]))
    rows = [json.loads(p.read_text()) for p in frames]
    if not rows or rows[0]["env"]["steps"] != 0:
        raise ValueError("expected a reset frame")
    states = np.stack([measured(r) for r in rows])
    outside = (states < limits["q01"]) | (states > limits["q99"])
    # Synthetic round trip with one fixed measured anchor for all samples.
    # Boundaries here are policy chunks, not Ora's 30 Hz control rows.
    error = 0.
    for offset in (3, 13):
        initial = rot6d(states[0, offset:offset+6])
        for state in states:
            current = rot6d(state[offset:offset+6])
            relative = current @ initial.T
            decoded = rot6d(relative[:, :2].T.flatten()) @ initial
            error = max(error, float(np.max(np.abs(decoded - current))))
    return dict(case=rows[0]["case"], frames=len(rows), outside_per_dim=outside.sum(axis=0).tolist(),
                reset_outside=np.flatnonzero(outside[0]).tolist(), rotation_roundtrip_max=error,
                calibrated=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(inspect(args.run, args.stats)))

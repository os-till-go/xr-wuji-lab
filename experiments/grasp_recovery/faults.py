"""Read-only RoboRecover intake and checkpoint checks for the four conditional continuations."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

import numpy as np


RELEASE = "1b5f9a37417e737a35431e7d4f093fecec308a57"
ROBOTWIN = "c3ddfa8b97d5519efa828b075999bd0006778e5e"
MANIFESTS = {
    "index.csv": "9e14ede8e1ea95b20f964c5aa7a00393da315c6432dcccba95f70dfeceaad424",
    "dependencies.lock.json": "21d8af7068724b3f222c89a275b17ff1736af2c1ee5fe18ce1ce1794355e3209",
    "splits/robotwin_test.csv": "b1428aadaa2195a405b4714d89aa27c78a4f396cb99a7a887e53ce80e0e84f84",
    "metadata/snapshot-sha256.json": "c65ae57f337c0fbd330c7c148d18d95513aac01579779d81163a7e190583c5ab",
}
LIMIT_FILE = "task_config/_eval_step_limit.yml"
LIMIT_DIGEST = "41c62bd26184977bae45aee555edd0cc21de5cddf560c2595921fc23a1e3b551"
LIMITS = {"blocks_ranking_rgb": 1200, "place_cans_plasticbox": 800}
CASES = {26: ("blocks_ranking_rgb", 20, 429), 27: ("blocks_ranking_rgb", 1, 421),
         42: ("place_cans_plasticbox", 33, 36), 166: ("place_cans_plasticbox", 18, 176)}
STATE_KEYS = ("poses", "vel", "qpos", "qvel", "roots")


def verified(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"release checksum mismatch for {path.name}")
    return raw


def check_budget(state, task, prefix):
    if (task not in LIMITS or state["task"] != task or type(state["steps"]) is not int
            or state["steps"] != prefix or type(state["step_limit"]) is not int
            or state["step_limit"] != LIMITS[task] or state["done"] is not False
            or state["success"] is not False or not 0 < prefix < state["step_limit"]):
        raise ValueError("fork is terminal or its original row counter/budget differs")
    return state["step_limit"] - prefix


def compare_state(live, snapshot, *, initial=False):
    """Offline validator matching the upstream published snapshot tolerances."""
    keys = STATE_KEYS if initial else (*STATE_KEYS, "drives", "grip")
    for name in keys:
        expected = snapshot[("start_" if initial else "") + name]
        actual = np.asarray(live[name])
        if (expected.shape != actual.shape or not np.isfinite(actual).all()
                or not np.allclose(expected, actual, atol=1e-5, rtol=0)):
            raise ValueError(f"physical checkpoint differs at {name}")


def check_checkpoint(native, captured, snapshot, *, index):
    """Compare a replay checkpoint without modifying counters or exposing state to the monitor."""
    task, seed, count = CASES[index]
    if native["seed"] != seed or int(snapshot["steps"]) != count:
        raise ValueError("wrong seed or saved prefix length")
    compare_state(captured, snapshot)
    return check_budget(native, task, count)


def inspect_release(root):
    raw = {name: verified(root / name, digest) for name, digest in MANIFESTS.items()}
    revision = json.loads(raw["dependencies.lock.json"])["RoboTwin"]
    if revision["revision"] != ROBOTWIN:
        raise ValueError("unexpected simulator lock")
    rows = {int(row["index"]): row for row in csv.DictReader(io.StringIO(raw["index.csv"].decode()))
            if row["platform"] == "robotwin"}
    split = list(csv.DictReader(io.StringIO(raw["splits/robotwin_test.csv"].decode())))
    archives = json.loads(raw["metadata/snapshot-sha256.json"])
    records = []
    for index, (task, seed, count) in CASES.items():
        record = rows[index]
        selected = split[index]
        path = record["scenario"]
        archive = record["snapshot"]
        metadata = record["metadata"]
        if (record["sample_id"] != selected["sample_id"] or record["scenario_sha256"] != selected["sha256"]
                or path != "scenarios/" + selected["path"] or selected["task_name"] != task
                or archives[archive] != record["snapshot_sha256"]
                or not count == int(record["replay_prefix_steps"]) == int(selected["replay_prefix_steps"])):
            raise ValueError("scenario and split records disagree")
        scenario = json.loads(verified(root / path, selected["sha256"]))
        meta = json.loads(verified(root / metadata, archives[metadata]))
        actions = np.asarray(scenario["actions"], dtype=float)
        if (scenario["task_name"] != task or scenario["task_config"] != "demo_clean"
                or scenario["seed"] != seed or scenario["episode_idx"] != seed
                or scenario["action_type"] != "qpos" or scenario["action_format"] != "robotwin_qpos_14d"
                or scenario["annotated_step"] + 1 != count or actions.shape != (count, 14)
                or not np.isfinite(actions).all() or not scenario["instruction"].strip()
                or meta["instruction"] != scenario["instruction"] or meta["task"] != task
                or meta["index"] != index or meta["id"] != selected["sample_id"] or meta["seed"] != seed
                or meta["mode"] != "qpos" or meta["steps"] != count or meta["expected"] != count
                or meta["done"] is not False or meta["stage"] != scenario["s_stage"]
                or meta["error"] != scenario["d_stage"]):
            raise ValueError("inconsistent fault metadata or native qpos prefix")
        with np.load(io.BytesIO(verified(root / archive, archives[archive])), allow_pickle=False) as data:
            if data["steps"].shape != () or int(data["steps"]) != count:
                raise ValueError("snapshot counter differs from recorded prefix")
            for key in ("drives", "grip"):
                if not data[key].size or not np.isfinite(data[key]).all():
                    raise ValueError(f"invalid controller checkpoint {key}")
            for key in STATE_KEYS:
                if (data[key].shape != data["start_" + key].shape or not np.isfinite(data[key]).all()
                        or not np.isfinite(data["start_" + key]).all()):
                    raise ValueError(f"invalid handoff array {key}")
        records.append(dict(index=index, task=task, seed=seed, stage=meta["stage"], error=meta["error"],
                            sample_id=record["sample_id"], native_limit=LIMITS[task], prefix=count,
                            remaining=LIMITS[task]-count, instruction=scenario["instruction"]))
    return dict(release=RELEASE, robotwin_revision=ROBOTWIN, records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True, help="private checkout of the pinned release")
    parser.add_argument("--robotwin", type=Path, required=True, help="check the native budget file in this checkout")
    args = parser.parse_args()
    verified(args.robotwin / LIMIT_FILE, LIMIT_DIGEST)
    print(json.dumps(inspect_release(args.release), indent=2))


if __name__ == "__main__":
    main()

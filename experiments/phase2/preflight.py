"""Audit the frozen Phase 2 plan and the local XR OpenPI template without device or model I/O."""
import argparse
import asyncio
import csv
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import cases
import lab
from sim_budget import private_adapter

PLAN = Path(__file__).with_name("core_trials.csv")
GROUPS = {"G-P": ("GPT", "pi0.5"), "R-P": ("RUA-R1", "pi0.5"),
          "R-O": ("RUA-R1", "Ora"), "G-O": ("GPT", "Ora")}
SIDES = ("left", "right")
SLOTS = {"camera_front": "camera.front", "camera_left": "camera.left_wrist", "camera_right": "camera.right_wrist"}


def check_plan(path=PLAN):
    """Validate both batches and rotating order against the pinned seed table."""
    specs = cases.cases()
    with path.open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    order = [side + f"{i:02}" for i in range(1, 6) for side in "BC"]
    groups = list(GROUPS)
    if len(rows) != len(order) * len(groups):
        raise ValueError("expected 10 four-way comparisons")
    for index, row in enumerate(rows):
        block, offset = divmod(index, len(groups))
        key = order[block]
        group = groups[(block + offset) % len(groups)]
        brain, executor = GROUPS[group]
        spec = specs[key]
        expected = dict(order=str(index + 1), batch="1" if index < 8 else "2", trial_id=f"{key}_{group}",
                        case_id=key, task=spec["task"], seed=str(spec["seed"]), config=spec["config"],
                        group=group, brain=brain, executor=executor, source="cases.py", status="planned")
        if row != expected:
            raise ValueError(f"trial {index+1} differs from the frozen plan: expected {key}_{group}")
    return dict(trials=len(rows), batch_sizes=[8, 32], groups=list(GROUPS),
                first_batch=[r["trial_id"] for r in rows[:8]],
                instruction_sha256={k: specs[k]["instruction_sha256"] for k in order})


async def describe(joints):
    """Run local RAP discovery on a metadata-only worker. No server or SAPIEN."""
    from rap.device_names import DeviceNames
    from rap.io import CapabilityIO
    from rap.protocol import rap_pb2 as pb
    from rap.runtime import Runtime

    def metadata(method, **kwargs):
        if method not in {"intrinsics", "env_state", "stop"}:
            raise AssertionError(method)
        return {}

    with TemporaryDirectory() as tmp:
        worker = SimpleNamespace(info=dict(task="offline", joint_names=joints), call=metadata, close=lambda: None)
        adapter = private_adapter(lab.RAP / "rap", Path(tmp) / "runtime")(worker)
        runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices, env=adapter)
        try:
            runtime.io = CapabilityIO(runtime)
            native = await runtime.io.describe(pb.DescribeRequest())
            return DeviceNames(runtime.io.devices).describe(native)
        finally:
            await runtime.close()


def interpolation(duration):
    """Count native planner rows for a synthetic joint target without starting the worker."""
    from rap.adapters.robotwin.worker import Env

    joint = SimpleNamespace(get_limits=lambda: [(-1., 1.)])
    robot = SimpleNamespace(left_arm_joints=[joint] * 6)
    fixture = SimpleNamespace(env=SimpleNamespace(robot=robot), joint_state=lambda _: ([0.] * 6, 0.5),
                              _fingers=lambda _: (0.5, (0., 1.)))
    action = dict(positions=[0.01] * 6, gripper=0.51, completion="commands_sent")
    if duration is not None:
        action["duration_s"] = duration
    _, steps, positions, _, openings = Env._plan(fixture, dict(instance_id="left", action=action))
    if len(positions) != steps or len(openings) != steps:
        raise ValueError("inconsistent arm and gripper lengths")
    return steps


def negotiate(joints):
    from google.protobuf.json_format import MessageToDict
    from cerebellum_robot.rap_cameras import rgb_slots
    from cerebellum_robot.motion_bridge import ROBODOJO_JOINT_DT_S
    from data_sources.vla_negotiation import negotiate as xr_negotiate

    description = asyncio.run(describe(joints))
    slots = {name: cap.instance_id for name, cap in rgb_slots(description).items()}
    if slots != SLOTS:
        raise ValueError("camera roles differ from the expected RoboTwin setup")
    public = MessageToDict(description, preserving_proto_field_name=True)
    descriptor = dict(rap_devices=public["devices"], rap_capabilities=public["capabilities"],
                      rpc_service="rap.v3.RAP", protocol_version=description.protocol_version,
                      cameras=[dict(id=name) for name in slots])
    option = dict(id="pi05", transport="openpi-joint14", model_control_hz=25, action_horizon=50)
    _, decision = xr_negotiate(descriptor, option)
    intervals = {cap["instance_id"]: cap["semantics"]["control_interval_s"]
                 for cap in descriptor["rap_capabilities"]
                 if cap["capability"] == "move_joints" and cap["instance_id"] in {"arm.left", "arm.right"}}
    return dict(transport=option["transport"], cameras=slots, declared_interval_s=intervals,
                synthetic_planned_steps=dict(default=interpolation(None), template=interpolation(ROBODOJO_JOINT_DT_S)),
                template_row_s=ROBODOJO_JOINT_DT_S, compatible=decision["compatible"],
                reasons=[reason["code"] for reason in decision["reasons"]])


def replay(folder):
    """Use only the original reset RGB and arm states, never an action or a model."""
    from verify_xr_pipeline import observation
    from cerebellum_robot.vla import openpi_joint14_encode_observation, VLAProtocolError
    from sim_episode import rgb_digest
    import numpy as np

    ref = json.loads((folder / "reference.json").read_text())
    spec = cases.select(ref["case"])
    if any(ref.get(k) != v for k, v in spec.items()):
        raise ValueError("reference differs from the pinned case")
    artifacts = folder / "artifacts"
    starts = []
    for path in (artifacts / "responses").glob("*.json"):
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != path.stem:
            raise ValueError("observation archive digest mismatch")
        samples = json.loads(data)["samples"]
        if any(s["target"] == {"instance_id": "environment", "capability": "state"}
               and s["values"]["physics_step"] == 0 for s in samples):
            starts.append(samples)
    if len(starts) != 1:
        raise ValueError("expected one default reset observation")
    samples, = starts
    facts = observation(samples, 0)
    lookup = {(s["target"]["instance_id"], s["target"]["capability"]): s for s in samples}
    cases.verify_start(spec, lookup["environment", "state"]["values"])
    arms = {side: lookup["arm." + side, "state"] for side in SIDES}
    states = {side: arm["values"] for side, arm in arms.items()}
    if states != ref["arms"]:
        raise ValueError("reset arm state mismatch")
    joints = {side: arm["semantics"]["joint_names"] for side, arm in arms.items()}
    if any(len(names) != 6 or len(set(names)) != 6 for names in joints.values()):
        raise ValueError("expected six distinct joints per arm")
    views = {}
    for slot, camera in SLOTS.items():
        sample = lookup[camera, "rgb"]
        # The archive can be copied between hosts. Ignore its absolute paths.
        path = artifacts / Path(sample["path"]).name
        if path.is_symlink() or path.suffix != ".png":
            raise ValueError("expected archived PNG")
        data = path.read_bytes()
        name = "head" if slot == "camera_front" else camera.split(".")[1]
        if rgb_digest(data) != ref["reset_camera_rgb_sha256"][name]:
            raise ValueError(f"reset RGB mismatch for {camera}")
        views[slot] = data

    try:
        openpi_joint14_encode_observation(states, views, spec["instruction"])
        error = None
    except VLAProtocolError as exc:
        error = str(exc)
    # Control: synthetic grippers only. Never alias the measured opening to native policy state.
    control = {side: dict(joints_pos=states[side]["joints_pos"], gripper_native=fill)
               for side, fill in zip(SIDES, (0.25, 0.75))}
    encoded, _, _ = openpi_joint14_encode_observation(control, views, spec["instruction"])
    expected = [v for side in SIDES for v in [*control[side]["joints_pos"], control[side]["gripper_native"]]]
    if (encoded["prompt"] != spec["instruction"] or encoded["state"].shape != (14,)
            or not np.array_equal(encoded["state"], np.asarray(expected, dtype=np.float32))):
        raise ValueError("unexpected OpenPI prompt or state")
    return joints, dict(case=spec["case"], skew_ms=facts["skew_ms"], original_encoding_error=error,
                        synthetic_gripper_control=dict(state_dim=14, images_chw={
                            name: list(image.shape) for name, image in encoded["images"].items()}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="Local copy of a verify_xr_pipeline.py RoboTwin directory")
    args = parser.parse_args()
    lab.check_sources()
    core = lab.XR / "xr-cerebellum/cerebellum"
    sys.path[:0] = [str(core / "platform"), str(core / "robot/src")]
    result = dict(plan=check_plan(), offline_only=True, trials_started=0)
    if args.run:
        joints, result["replay"] = replay(args.run)
    else:
        joints = {side: [f"{side}_{n}" for n in range(6)] for side in SIDES}
    result["openpi"] = negotiate(joints)
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

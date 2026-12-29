"""Single-action simulator diagnostics. No model, physical device or external RAP endpoint."""
import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import time

from cases import select, verify_start
from lab import HEXA, ROOT, check_pin, twin_args


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def check_reference(spec, reset, reference):
    """Equal pixels are necessary evidence, not proof of identical physics."""
    for key, value in (("actual_seed", spec["seed"]), ("step_lim_actual", spec["step_limit"]),
                       ("instruction_sha256", spec["instruction_sha256"]),
                       ("reset_camera_rgb_sha256", reset["reset_camera_rgb_sha256"])):
        if reference.get(key) != value:
            raise ValueError(f"reference mismatch: {key}")


def command_for(mode, side, arms, replay=None):
    from sim_episode import pb, struct, target
    if mode == "joint":
        q = list(arms[side]["joints_pos"])
        if not q or not all(map(math.isfinite, q)):
            raise ValueError("invalid joints")
        q[0] += .01
        return pb.WriteTarget(instance_id="arm." + side, capability="move_joints",
                              values=struct(dict(positions=q, duration_s=.4, completion="target_reached")))
    if mode == "lift":
        return target(dict(operation="translate", arm=side, delta=[0., 0., .01]), arms)
    if mode == "replay" and replay["arm"] == side and replay["operation"] == "translate":
        return target(replay, arms)
    raise ValueError("expected one same-arm translation")


def measure(cmd, before, after):
    from google.protobuf.json_format import MessageToDict
    from rap.adapters.pose import errors
    goal = MessageToDict(cmd.values)
    if cmd.capability == "move_joints":
        observed = after["joints_pos"]
        delta = observed[0] - before["joints_pos"][0]
        error = max(abs(x-y) for x, y in zip(observed, goal["positions"], strict=True))
        return dict(delta_rad=delta, max_error_rad=error,
                    reached=math.isfinite(error) and error <= .001 and delta > .005)
    pose = after["end_pose"]
    dist, angle = errors(pose, goal["target_pose"])
    motion = math.dist(pose[:3], before["end_pose"][:3])
    return dict(motion_m=motion, error_m=dist, error_rad=angle,
                reached=motion > .001 and dist <= .001 and angle <= .02)


async def probe(client, adapter, obs, args, spec, out):
    from google.protobuf.json_format import MessageToDict
    from sim_episode import observe, pb, save

    async def record_observation(phase, arms):
        from xr_tcp import check_observation
        try:
            report = await check_observation(client, arms)
        except Exception as exc:
            save(out, "observation-" + phase, dict(passed=False, error=type(exc).__name__,
                                                  detail=str(exc) if isinstance(exc, ValueError) else ""))
            raise
        save(out, "observation-" + phase, dict(passed=True, **report))
        return report

    before = adapter.get_env_state(include_score=True)
    verify_start(spec, before)
    reset = read(out / "reset.json")
    if args.reference:
        check_reference(spec, reset, read(args.reference))
    result = dict(case=spec["case"], mode=args.mode, reference_checked=bool(args.reference),
                  planner=args.planner, diagnostic_only=True)
    if args.mode == "reset":
        return dict(result, passed=True)
    replay = None
    if args.mode == "replay":
        previous = read(args.from_run / "intent.json")
        if any(previous.get(k) != v for k, v in spec.items()) or read(args.from_run / "reset.json") != reset:
            raise ValueError("replay requires the same case, RGB and measured start")
        replay = read(args.from_run / "0-write-intent.json")
    side = args.arm
    if getattr(args, 'xr_helper', False):
        from xr_tcp import lift_target
        result["observation"] = await record_observation("before", obs[1])
        cmd = lift_target(await client.describe(timeout=15), obs[1], side,
                          before["episode_id"], before["physics_step"])
        result["builder"] = "xr.move_to"
    else:
        cmd = command_for(args.mode, side, obs[1], replay)
    request = pb.WriteInput(request_id=out.name, targets=[cmd])
    save(out, "command", MessageToDict(request))
    replies = [MessageToDict(m) async for m in client.write(iter([request]), timeout=120)]
    save(out, "receipts", replies)
    after = adapter.get_env_state(include_score=True)
    save(out, "after", after)
    if after["episode_id"] != before["episode_id"]:
        raise RuntimeError("episode changed")
    _, arms = await observe(client)
    save(out, "measured", arms)
    if getattr(args, 'xr_helper', False):
        result["observation_after"] = await record_observation("after", arms)
    metrics = measure(cmd, obs[1][side], arms[side])
    status = replies[-1].get("status") if replies else None
    steps = after["physics_step"] - before["physics_step"]
    return dict(result, status=status, physics_delta=steps, **metrics,
                passed=status == "succeeded" and steps > 0 and metrics["reached"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["reset", "joint", "lift", "replay"])
    p.add_argument("--case", default="B01")
    p.add_argument("--arm", choices=["left", "right"], default="right")
    p.add_argument("--planner", choices=["mplib_RRT", "curobo"], default="mplib_RRT")
    p.add_argument("--sim-write", action="store_true")
    p.add_argument("--device", default="cuda:0")
    p.add_argument("--reference", type=Path, help="Local reset_fingerprint.json")
    p.add_argument("--from-run", type=Path, help="A new sim_episode diagnostic directory")
    p.add_argument("--out", type=Path, help="New diagnostic directory")
    p.add_argument("--quiet", action="store_true", help="Do not print the task before preflight")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--xr-helper", action="store_true",
                   help="Build the isolated lift through XR move_to and check the camera clocks")
    args = p.parse_args()
    if args.xr_helper and args.mode != "lift":
        p.error("--xr-helper requires lift")
    if (args.mode == "replay") != bool(args.from_run):
        p.error("--from-run is required for replay only")
    if args.mode != "reset" and not (args.sim_write or args.dry_run):
        p.error("use --sim-write for a single isolated simulator action")
    check_pin(HEXA)
    spec = select(args.case)
    if not args.quiet:
        print(json.dumps(dict(**spec, mode=args.mode, planner=args.planner)), flush=True)
    if args.dry_run:
        return
    from sim_episode import save, session
    out = args.out.resolve() if args.out else ROOT / "runs" / f"probe-{args.case}-{args.mode}-{args.planner}-{time.time_ns()}"
    vars(args).update(spec)
    twin_args(args, out)  # Check worker interpreter and native task files.
    os.environ["ROBOTWIN_PLANNER"] = args.planner
    print(out, flush=True)

    async def execute(client, adapter, obs):
        return await probe(client, adapter, obs, args, spec, out)

    result = asyncio.run(session(os.environ["ROBOTWIN_ROOT"], os.environ["ROBOTWIN_PYTHON"],
                                 out, spec, execute, device=args.device,
                                 curobo_budget=args.planner == "curobo", kind="probe",
                                 mode=args.mode, arm=args.arm, xr_helper=args.xr_helper))
    save(out, "diagnosis", result)
    print(json.dumps(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

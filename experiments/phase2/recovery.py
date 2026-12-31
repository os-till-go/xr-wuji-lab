"""Reobserve B01 after a missed grasp, holding one language instruction fixed."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import cases
from experiments.phase2 import audit_loop, paired_replay, pi05_policy, reopen_probe, robotwin_probe
from experiments.phase2.paired_replay import read
from experiments.phase2.pi05_policy import verify_repeat
from experiments.phase2.replay_miss import FORK, restore_miss

CHUNKS = 6
PROMPTS = {
    "task": cases.select("B01")["instruction"],
    "recover": ("Open the left gripper, pick up the blue block with the left arm, and place it "
                "to the right of the green block to complete the red, green, blue row. Release it on the table."),
    "open": reopen_probe.PROMPTS["open"],
}


def validate_source(source, objects):
    summary = audit_loop.audit(source, objects, 38, interrupted=True)
    start = read(source / f"frame-{FORK}.json")
    if (summary["case"] != "B01" or summary["rows"] != 480 or start["env"]["steps"] != FORK * 32
            or start["env"]["done"] or start["measured"]["left"]["gripper"] != 0):
        raise ValueError("expected the frozen B01 missed grasp")


def audit(folder, source, mode, controls):
    with (source / "actions.jsonl").open() as original, (folder / "prefix.jsonl").open() as prefix:
        for _ in range(FORK * 32):
            if json.loads(next(prefix)) != json.loads(next(original)):
                raise ValueError("prefix changed")
        if prefix.read():
            raise ValueError("unexpected prefix rows")
    for i in range(FORK + 1):
        before = read(folder / f"frame-{i}.json")
        paired_replay.verify_frame(read(source / f"frame-{i}.json"), before)
    return audit_suffix(folder, before, mode, FORK, CHUNKS, read(controls / f"{mode}-{42 + FORK}.json"))


def audit_suffix(folder, before, mode, offset, chunks, control, *, prompt=None):
    """Verify dispatch and feedback starting from a previously checked boundary."""
    if prompt is None:
        prompt = PROMPTS[mode]
    if before["env"]["steps"] != offset * 32 or before["env"]["done"]:
        raise ValueError("invalid starting boundary")
    rows = [json.loads(s) for s in (folder / "actions.jsonl").read_text().splitlines()]
    stats = []
    for index in range(offset, offset + chunks):
        if before["env"]["done"]:
            break
        frame = folder / f"frame-{index}.npz"
        pi05_policy.observation(frame, prompt)
        reply = read(folder / f"reply-{index}.json")
        request = read(folder / f"request-{index}.json")
        if (Path(request["frame"]).name != frame.name or request["seed"] != 42 + index or request["prompt"] != prompt
                or reply["device"] != "cpu" or not reply["images"]):
            raise ValueError("request or policy mismatch")
        paired_replay.checked_actions(reply, index, prompt)
        if index == offset:
            verify_repeat(control, reply)
        after = read(folder / f"frame-{index + 1}.json")
        a, b = before["env"], after["env"]
        if (after["case"] != "B01" or any(b[k] != a[k] for k in ("task", "seed", "instruction", "step_limit"))
                or b["steps"] > b["step_limit"] or b["done"] != (b["success"] or b["steps"] == b["step_limit"])):
            raise ValueError("case or terminal state mismatch")
        part = rows[a["steps"] - offset * 32:b["steps"] - offset * 32]
        audit_loop.trace(part, a, b, reply)
        observed = [r["left_open"] for r in part]
        if any(not 0 <= v <= 1 for v in observed) or observed[-1] != after["measured"]["left"]["gripper"]:
            raise ValueError("left gripper trace differs from boundary")
        stats.append(dict(row=b["steps"], physics=b["physics_step"], seed=42 + index,
                          max_command=max(min(1., max(0., r["action"][6])) for r in part),
                          max_measured=max(observed), end_measured=observed[-1],
                          objects=paired_replay.distances(after)))
        before = after
    end = before["env"]
    pi05_policy.observation(folder / f"frame-{offset + len(stats)}.npz", prompt)
    terminal = read(folder / "terminal.json")
    reason = "done" if end["done"] else "probe_limit"
    if (terminal["state"] != end or terminal["policy_exited"] is not True or read(folder / "STOP")["cause"] != reason
            or len(rows) != end["steps"] - offset * 32
            or any(len(list(folder.glob(f"frame-*.{ext}"))) != offset + len(stats) + 1 for ext in ("json", "npz"))
            or any(len(list(folder.glob(f"{key}-*.json"))) != len(stats) for key in ("request", "reply"))):
        raise ValueError("unverified stop or extra actions")
    return dict(diagnostic_only=True, mode=mode, chunks=stats, success=end["success"], reason=reason,
                first_half_open=next((r["env"]["steps"] for r in rows if r["left_open"] >= 0.5), None),
                first_wide_open=next((r["env"]["steps"] for r in rows if r["left_open"] >= 0.8), None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "objects", "controls", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--mode", required=True, choices=PROMPTS)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--sim-write", action="store_true")
    args = parser.parse_args()
    source, folder = args.source.resolve(strict=True), args.out.resolve()
    controls = args.controls.resolve(strict=True)
    validate_source(source, args.objects)
    if args.sim_write:
        if not args.checkpoint:
            parser.error("--sim-write needs --checkpoint")
        args.checkpoint = args.checkpoint.resolve(strict=True)
        args.device, args.rows, args.chunks = "cpu", 32, CHUNKS
        args.reset, args.fixed_prompt, args.brain_site = source, None, None
        root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
        sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
        from rap.adapters.robotwin.worker import Env

        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        os.chdir(root)
        os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
        spec = cases.select("B01")
        worker = Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")
        try:
            deadline = time.monotonic() + 1200

            def stopped():
                return (folder / "STOP").exists() or time.monotonic() >= deadline

            fork = restore_miss(worker, source, folder, stopped)
            if stopped():
                raise InterruptedError("stopped before reobservation")
            robotwin_probe.run_policy(worker, spec, folder, args, fork, recovery=(FORK, PROMPTS[args.mode]))
        finally:
            worker.close()
    result = audit(folder, source, args.mode, controls)
    if args.sim_write:
        robotwin_probe.write_json(folder / "recovery.json", result)
    elif read(folder / "recovery.json") != result:
        raise ValueError("saved summary differs from audit")
    print(json.dumps(result))


if __name__ == "__main__":
    main()

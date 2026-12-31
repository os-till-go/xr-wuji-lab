"""B01 row 648 feedback experiment. Dispatch only audited, frozen policy outputs."""
import argparse
import csv
from itertools import islice
import json
import os
from pathlib import Path
import sys
import time

import cases
from experiments.phase2 import audit_loop, compare_placement, finish_recovery as finish, placement_inputs, placement_views
from experiments.phase2 import paired_replay as pairs, pi05_policy as policy, robotwin_probe as probe
from experiments.phase2.paired_replay import read
from experiments.phase2.placement_inputs import SPLIT

FIRST, MID, END = finish.FORK, finish.FORK + 1, finish.FORK + 2
BASE = FIRST * 32


def reference(source, objects, previous, finished):
    branch = finish.verify_source(source, objects, previous)
    original = finished / "task"
    summary = finish.audit(original, branch, read(finished / "control-task.json"))
    if (summary != read(original / "finish.json") or summary["success"]
            or summary["chunks"][0]["row"] != BASE + 32):
        raise ValueError("expected complete original B01 failure")
    return branch, original


def compare_prefix(folder, original, boundary):
    """Require the entire shared action and physics prefix, including contact impulses."""
    rows = boundary["env"]["steps"] - BASE
    steps = boundary["env"]["physics_step"] - read(original / f"frame-{FIRST}.json")["env"]["physics_step"]
    if rows not in (SPLIT, 32) or steps <= 0:
        raise ValueError("invalid shared boundary")
    for name, count in (("actions.jsonl", rows), ("placement.jsonl", steps)):
        with (folder / name).open() as current, (original / name).open() as frozen:
            expected = list(islice(map(json.loads, frozen), count))
            if len(expected) != count or list(islice(map(json.loads, current), count)) != expected:
                raise ValueError(f"shared prefix changed in {name}")


def check_boundary(folder, index, before, rows, reply, start, count):
    frame = read(folder / f"frame-{index}.json")
    policy.observation(folder / f"frame-{index}.npz", finish.PROMPT)
    state = frame["env"]
    audit_loop.trace(rows, before["env"], state, reply, start=start, count=count)
    if (frame["case"] != "B01" or state["done"] != state["success"]
            or any(state[k] != before["env"][k] for k in ("task", "seed", "instruction", "step_limit"))
            or any(not 0 <= row["left_open"] <= 1 for row in rows)
            or rows[-1]["left_open"] != frame["measured"]["left"]["gripper"]):
        raise ValueError("invalid B01 feedback")
    return frame


def audit(folder, branch, original, *, hold=None, prediction=None):
    fork = finish.verify_replay(folder, branch)
    old = read(original / f"reply-{FIRST}.json")
    rows = list(map(json.loads, (folder / "actions.jsonl").read_text().splitlines()))
    mid = check_boundary(folder, MID, fork, rows[:SPLIT], old, 0, SPLIT)
    compare_prefix(folder, original, mid)
    if hold is None:
        new, start = old, SPLIT
    else:
        pairs.verify_frame(read(hold / f"frame-{MID}.json"), mid)
        placement_inputs.check_reply(prediction, MID, MID)
        new, start = prediction, 0
    end = check_boundary(folder, END, mid, rows[SPLIT:], new, start, 32 - SPLIT)
    if hold is None:
        compare_prefix(folder, original, end)
        pairs.verify_frame(read(original / f"frame-{FIRST+1}.json"), end)
    state = end["env"]
    reason = "done" if state["success"] else "probe_limit"
    terminal = read(folder / "terminal.json")
    if (terminal != dict(state=state, diagnostic_only=True) or read(folder / "STOP") != dict(cause=reason)
            or len(rows) != state["steps"] - BASE or state["steps"] > BASE + 32
            or any(len(list(folder.glob(f"frame-*.{ext}"))) != END + 1 for ext in ("npz", "json"))):
        raise ValueError("inconsistent stop or additional actions")
    placement = finish.placement(folder, [dict(physics=f["env"]["physics_step"]) for f in (mid, end)])
    result = compare_placement.first_block(folder, end_frame=END)
    views = {str(index): placement_views.inspect(folder, index) for index in (FIRST, MID, END)}
    if hold is not None:
        for index in (FIRST, MID):
            if views[str(index)] != placement_views.inspect(hold, index):
                raise ValueError("camera or visibility mismatch at feedback fork")
    return dict(diagnostic_only=True, mode="hold" if hold is None else "replan",
                reason=reason, result=result, views=views, placement=placement,
                predictions=[old["action_sha256"], new["action_sha256"]],
                rows_executed=[SPLIT, len(rows) - SPLIT], second_start=start,
                plan_fallbacks=sum(not all(r["plan"]["ok"]) for r in rows),
                elapsed_s=(end["timestamp_ns"] - read(folder / "frame-0.json")["timestamp_ns"]) / 1e9)


def run(worker, source, branch, original, folder, stopped, *, hold=None, prediction=None):
    finish.restore(worker, source, folder, branch, stopped)
    placement_views.record(worker.env, folder, FIRST)
    old = pairs.checked_actions(read(original / f"reply-{FIRST}.json"), FIRST, finish.PROMPT)
    with finish.record_placement(worker, folder) as contacts, (folder / "actions.jsonl").open("x") as journal:
        probe.execute_chunk(worker, old, SPLIT, stopped, journal, measure_left=True)
        if stopped():
            raise InterruptedError("stopped before feedback")
        mid = probe.capture(worker, finish.SPEC, folder, MID)
        placement_views.record(worker.env, folder, MID)
        contacts.flush()
        compare_prefix(folder, original, mid)
        actions, start = old, SPLIT
        if hold is not None:
            pairs.verify_frame(read(hold / f"frame-{MID}.json"), mid)
            policy.observation(folder / f"frame-{MID}.npz", finish.PROMPT)
            actions, start = placement_inputs.check_reply(prediction, MID, MID), 0
        probe.execute_chunk(worker, actions, 32 - SPLIT, stopped, journal, measure_left=True, start=start)
        if stopped():
            raise InterruptedError("stopped during placement")
        end = probe.capture(worker, finish.SPEC, folder, END)
        placement_views.record(worker.env, folder, END)
    state = end["env"]
    probe.write_json(folder / "STOP", dict(cause="done" if state["done"] else "probe_limit"))
    time.sleep(0.25)
    if state != worker.env_state():
        raise RuntimeError("motion after stop")
    probe.write_json(folder / "terminal.json", dict(state=state, diagnostic_only=True))


def simulate(folder, source, branch, original, **options):
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env

    folder.mkdir(mode=0o700, exist_ok=False)
    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    spec = finish.SPEC
    worker = Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")
    try:
        deadline = time.monotonic() + 1200

        def stopped():
            return (folder / "STOP").exists() or time.monotonic() >= deadline

        run(worker, source, branch, original, folder, stopped, **options)
    finally:
        worker.close()


def trajectory(folder):
    """Export row-end diagnostics relative to the same fixed green-block position."""
    mid = read(folder / f"frame-{MID}.json")
    green = mid["objects_xyz_wxyz"]["block2"]
    with (folder / "actions.jsonl").open() as actions, (folder / "placement.jsonl").open() as contacts:
        for action in map(json.loads, actions):
            state = action["env"]
            for _ in action["checks"]:
                sample = json.loads(next(contacts))
            if sample["step"] != state["physics_step"] or sample["row"] != state["steps"]:
                raise ValueError("misaligned placement trajectory")
            yield dict(mode=folder.name, row=sample["row"], physics=sample["step"],
                       left_command=round(sample["command"][0], 6),
                       left_measured=round(action["left_open"], 6),
                       blue_y_minus_green_at_648_mm=round(1000 * (sample["xyz"][1] - green[1]), 6),
                       blue_z_minus_green_at_648_mm=round(1000 * (sample["xyz"][2] - green[2]), 6),
                       table_loaded=sample["table_impulse"] > 0, native_success=state["success"])


def export_trajectories(hold, replan, path):
    rows = [row for folder in (hold, replan) for row in trajectory(folder)]
    with path.open("x", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "objects", "previous", "finished", "root"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--mode", choices=("reference", "hold", "predict", "replan"), required=True)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--sim-write", action="store_true")
    parser.add_argument("--out-csv", type=Path, help="export both audited trajectories in replan read-only mode")
    args = parser.parse_args()
    if args.out_csv and (args.mode != "replan" or args.sim_write):
        parser.error("export requires a read-only replan audit")
    if args.sim_write and args.mode not in ("hold", "replan"):
        parser.error("only hold and replan can simulate")
    if bool(args.checkpoint) != (args.mode == "predict"):
        parser.error("--checkpoint is used only for CPU prediction")
    source, root = args.source.resolve(strict=True), args.root.resolve(strict=True)
    branch, original = reference(source, args.objects, args.previous.resolve(strict=True), args.finished.resolve(strict=True))
    if args.mode == "reference":
        print("Verified original task branch and frame 20 prediction.")
        return
    folder, hold = root / args.mode, root / "hold"
    options = {}
    if args.mode != "hold":
        if audit(hold, branch, original) != read(hold / "feedback.json"):
            raise ValueError("hold summary mismatch")
        old = read(original / f"reply-{FIRST}.json")
        if args.mode == "predict":
            summary = placement_inputs.predict(hold, root / "predict", old, args.checkpoint.resolve(strict=True))
            print(json.dumps(summary, allow_nan=False))
            return
        options = dict(hold=hold, prediction=placement_inputs.load(hold, root / "predict", old))
    if args.sim_write:
        simulate(folder, source, branch, original, **options)
    result = audit(folder, branch, original, **options)
    if args.sim_write:
        probe.write_json(folder / "feedback.json", result)
    elif read(folder / "feedback.json") != result:
        raise ValueError("saved feedback result changed")
    if args.out_csv:
        export_trajectories(hold, folder, args.out_csv)
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()

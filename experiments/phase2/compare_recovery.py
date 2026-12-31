"""Audit all B01 branches, optionally repeat each new CPU prediction, and export boundary metrics."""
import argparse
import csv
import json
import math
from pathlib import Path

from experiments.phase2 import finish_recovery as finish, pi05_policy as policy, recovery
from experiments.phase2.paired_replay import read, verify_frame, distances


def timeline(previous, run, mode, chunks):
    """Keep action-row measurements separate from object samples at block boundaries."""
    start = read(previous / f"frame-{recovery.FORK}.json")
    origin = start["objects_xyz_wxyz"]["block3"]
    for index in range(recovery.FORK, finish.FORK + len(chunks) + 1):
        folder = previous if index <= finish.FORK else run
        frame = read(folder / f"frame-{index}.json")
        xyz = frame["objects_xyz_wxyz"]["block3"]
        env = frame["env"]
        yield dict(mode=mode, row=env["steps"], physics=env["physics_step"],
                   left_open=round(frame["measured"]["left"]["gripper"], 6),
                   blue_height_change_mm=round(1000 * (xyz[2] - origin[2]), 4),
                   blue_horizontal_shift_mm=round(1000 * math.dist(xyz[:2], origin[:2]), 4),
                   blue_left_tcp_mm=round(distances(frame)["block3"]["left_mm"], 4),
                   success=env["success"])


def check_run(source, objects, previous, root, mode, model=None):
    branch = finish.verify_source(source, objects, previous, mode)
    folder = root / mode
    report = finish.audit(folder, branch, read(root / f"control-{mode}.json"), mode)
    if report != read(folder / "finish.json"):
        raise ValueError("continuation summary drift")
    if model is not None:
        for index in range(finish.FORK, finish.FORK + len(report["chunks"])):
            frame = folder / f"frame-{index}.npz"
            repeat = policy.infer(model, frame, recovery.PROMPTS[mode], 42 + index)
            policy.verify_repeat(read(folder / f"reply-{index}.json"), repeat)
    rows = []
    for current in (branch, folder):
        with (current / "actions.jsonl").open() as journal:
            rows.extend((r["env"]["steps"], r["left_open"]) for r in map(json.loads, journal))
    if [n for n, _ in rows] != list(range(recovery.FORK * 32 + 1, report["chunks"][-1]["row"] + 1)):
        raise ValueError("discontinuous measurements across the checkpoint")
    summary = dict(mode=mode, rows_executed=len(rows), success=report["success"],
                   first_half_open=next((n for n, v in rows if v >= 0.5), None),
                   first_wide_open=next((n for n, v in rows if v >= 0.8), None),
                   peak_measured=max(v for _, v in rows),
                   repeated_predictions=len(report["chunks"]) if model is not None else 0)
    return summary, list(timeline(branch, folder, mode, report["chunks"]))


def compare(source, objects, previous, root, out, model=None):
    records, summaries = [], []
    for mode in recovery.PROMPTS:
        verify_frame(read(previous / "task" / f"frame-{recovery.FORK}.json"),
                     read(root / mode / f"frame-{recovery.FORK}.json"))
        summary, rows = check_run(source, objects, previous, root, mode, model)
        summaries.append(summary)
        records.extend(rows)
    with out.open("x", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    return summaries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "objects", "previous", "root", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, help="add exact replay of new CPU predictions")
    args = parser.parse_args()
    model = policy.load(args.checkpoint.resolve(strict=True), "cpu") if args.checkpoint else None
    print(json.dumps(compare(args.source, args.objects, args.previous, args.root, args.out, model)))

"""Read-only CPU replay of the four named grasp-recovery development histories."""
import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from functools import partial
import hashlib
import json
from pathlib import Path

import numpy as np

from experiments.phase2.pi05_policy import CAMERAS
from experiments.phase2.robotwin_probe import digest


@dataclass(frozen=True)
class Source:
    task: str
    rows: int
    case: str
    success: bool
    resumed: bool = False


SOURCES = {
    "normal": Source("blocks_ranking_rgb", 457, "B01", True),
    "self_rescue": Source("blocks_ranking_rgb", 1200, "B01", False, resumed=True),
    "displacement": Source("place_cans_plasticbox", 800, "C01", False),
    "persistent": Source("blocks_ranking_rgb", 1200, "B01", False, resumed=True),
}
CHUNK = 32
SIDES = ("left", "right")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


class CachedCanDetector:
    """Replay SAM 3 predictions only on the exact archived input pixels."""

    def __init__(self, archive, predictions):
        from experiments.grasp_recovery.can_detector import PROMPTS, VIEWS
        source = SOURCES["displacement"]
        permitted = {f"frame-{i}.npz" for i in range((source.rows + CHUNK - 1) // CHUNK + 1)}
        expected = {name for name in permitted if (archive / name).is_file()}
        seen = set()
        self.by_rgb = {}
        with predictions.open() as stream:
            for line in stream:
                record = json.loads(line)
                frame = record["frame"]
                if frame not in expected or frame in seen:
                    raise ValueError("unknown or repeated cached frame")
                seen.add(frame)
                rgb = record["rgb"]
                if set(rgb) != set(VIEWS) or read((archive / frame).with_suffix(".json"))["rgb"] != rgb:
                    raise ValueError("detector input differs from recorded RGB")
                detections = record["detections"]
                if set(detections) != set(VIEWS) or any(set(view) != set(PROMPTS) for view in detections.values()):
                    raise ValueError("incomplete detector output")
                key = tuple(sorted(rgb.items()))
                if key in self.by_rgb and self.by_rgb[key] != detections:
                    raise ValueError("conflicting detections on identical pixels")
                self.by_rgb[key] = detections
        if seen != expected:
            raise ValueError("cached detector coverage is incomplete")

    def __call__(self, images):
        key = tuple(sorted((role, digest(image)) for role, image in images.items()))
        if key not in self.by_rgb:
            raise ValueError("no detection for these RGB pixels")
        return self.by_rgb[key]


def receipts(folder, source):
    """A post-action return with an advancing native clock is a completed simulation row."""
    names = ("prefix.jsonl", "replayed.jsonl", "actions.jsonl") if source.resumed else ("actions.jsonl",)
    by_row = {}
    for name in names:
        with (folder / name).open() as stream:
            for line in stream:
                event = json.loads(line)
                row, step = event["env"]["steps"], event["env"]["physics_step"]
                if type(row) is not int or not 1 <= row <= source.rows or row in by_row:
                    raise ValueError("unexpected or duplicate action return")
                action = np.asarray(event["action"], dtype=float)
                if type(step) is not int or step <= 0 or action.shape != (14,) or not np.isfinite(action).all():
                    raise ValueError("invalid native action return")
                # RoboTwin clips gripper goals into its unit interval.
                by_row[row] = step, dict(zip(SIDES, np.clip(action[[6, 13]], 0., 1.).tolist()))
    return by_row


def receipt_at(returns, first, last, before, after):
    if first > last:
        return "complete" if first == 1 and last == before == after == 0 else "unknown"
    step = before
    for row in range(first, last + 1):
        entry = returns.get(row)
        if entry is None or entry[0] <= step:
            return "unknown"
        step = entry[0]
    return "complete" if step == after else "unknown"


def common_inputs(path, frame, *, row, receipt, commands):
    """Project the archive into the monitor's public input schema before invoking it."""
    native = np.asarray(frame["native"], dtype=float)
    if native.shape != (14,) or not np.isfinite(native).all():
        raise ValueError("invalid native joint state")
    if row == 0:
        commands = dict(left=native[6], right=native[13])
    measured = {side: {key: frame["measured"][side][key] for key in ("gripper", "end_pose")}
                for side in SIDES}
    images = None
    if path.exists():
        with np.load(path, allow_pickle=False) as arrays:
            if not np.array_equal(native, arrays["state"]):
                raise ValueError("native state disagrees with frame")
            if all(key in arrays for key in CAMERAS):
                images = {}
                for key, role in CAMERAS.items():
                    rgb = arrays[key]
                    if rgb.dtype != np.uint8 or rgb.shape != (3, 240, 320):
                        raise ValueError("invalid recorded RGB array")
                    rgb = rgb.transpose(1, 2, 0)
                    if digest(rgb) != frame["rgb"][role]:
                        raise ValueError(f"recorded RGB digest mismatch in {role}")
                    images[role] = rgb
    stamp = frame["timestamp_ns"]
    # The archive stores the capture timestamp. Model an immediate observer at this boundary.
    return dict(row=row, captured_ns=stamp, now_ns=stamp, images=images, receipt=receipt, block_end=True,
                commands=commands, measured=measured)


def frames(folder, source):
    returns = receipts(folder, source)
    previous_row = previous_step = 0
    last_stamp = -1
    for index in range((source.rows + CHUNK - 1) // CHUNK + 1):
        expected = min(index * CHUNK, source.rows)
        frame = read(folder / f"frame-{index}.json")
        state = frame["env"]
        if (frame["case"] != source.case or state["task"] != source.task or state["steps"] != expected
                or state["seed"] != 100000 or frame["timestamp_ns"] <= last_stamp):
            raise ValueError("wrong history, boundary order or clock")
        step = state["physics_step"]
        receipt = receipt_at(returns, previous_row + 1, expected, previous_step, step)
        last_return = returns.get(expected)
        yield common_inputs(folder / f"frame-{index}.npz", frame, row=expected, receipt=receipt,
                            commands=last_return[1] if last_return is not None else {})
        previous_row, previous_step, last_stamp = expected, step, frame["timestamp_ns"]


def audit_source(folder, name):
    """Use native scores only for the offline source audit; never pass them to the monitor."""
    source = SOURCES[name]
    terminal = read(folder / "terminal.json")
    last = read(folder / f"frame-{(source.rows + CHUNK - 1) // CHUNK}.json")
    if (terminal["policy_exited"] is not True or terminal["state"] != last["env"]
            or terminal["state"]["done"] is not True or terminal["state"]["success"] is not source.success
            or terminal["state"]["steps"] != source.rows or read(folder / "STOP")["cause"] != "done"):
        raise ValueError("expected the audited historical terminal")
    if source.resumed:
        mode = "recover" if name == "persistent" else "task"
        record = read(folder / "finish.json")
        if record["mode"] != mode or record["rows_added"] != 560 or record["reason"] != "done":
            raise ValueError("wrong continuation checkpoint")
    else:
        from experiments.phase2.review_run import audit_fixed
        report = audit_fixed(folder)
        if report["mode"] != "task" or report["rows"] != source.rows or report["case"] != source.case:
            raise ValueError("expected fixed native policy task")


def replay(folder, name, factory):
    source = SOURCES[name]
    audit_source(folder, name)
    monitor = factory(source.task)
    events = []
    for obs in frames(folder, source):
        decision = monitor.observe(**obs)
        events.append(dict(row=obs["row"], decision_opportunity=0 < obs["row"] < source.rows,
                           rgb_present=obs["images"] is not None, receipt=obs["receipt"], decision=decision))
    return events


def summary(events):
    active = [event for event in events if event["decision_opportunity"]]
    states = Counter(event["decision"]["state"] for event in active)
    return dict(boundaries=len(events), intermediate=len(active), states=dict(sorted(states.items())),
                missing_rgb=sum(not event["rgb_present"] for event in events),
                unknown_receipts=sum(event["receipt"] == "unknown" for event in events),
                eligible_rows=[event["row"] for event in active if event["decision"]["eligible"]])


def export(out, records):
    out.mkdir(parents=True, exist_ok=False)
    totals = {name: summary(events) for name, events in records.items()}
    with (out / "events.jsonl").open("x") as stream:
        for name, events in records.items():
            for event in events:
                print(json.dumps(dict(history=name, **event), allow_nan=False), file=stream)
    with (out / "boundaries.csv").open("x", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("history", "row", "decision_opportunity", "rgb_present", "receipt",
                         "state", "reason", "side", "target", "target_visible", "anchor_row", "eligible"))
        for name, events in records.items():
            for event in events:
                d = event["decision"]
                writer.writerow((name, event["row"], int(event["decision_opportunity"]), int(event["rgb_present"]),
                                 event["receipt"], d["state"], d["reason"], d.get("side"), d.get("target"),
                                 d.get("target_visible"), d.get("anchor_row"), int(d["eligible"])))
    (out / "summary.json").write_text(json.dumps(totals, indent=2, sort_keys=True, allow_nan=False) + "\n")
    files = ("events.jsonl", "boundaries.csv", "summary.json")
    (out / "evidence.sha256").write_text("".join(
        f"{hashlib.sha256((out / name).read_bytes()).hexdigest()}  {name}\n" for name in files))
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in SOURCES:
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--c01-detections", required=True, type=Path,
                        help="private RGB-bound cache produced by can_detector on this C01 archive")
    parser.add_argument("--out", type=Path, required=True, help="new private output directory")
    args = parser.parse_args()
    from experiments.grasp_recovery.monitor import Monitor
    detector = CachedCanDetector(args.displacement, args.c01_detections)
    records = {}
    for name in SOURCES:
        factory = partial(Monitor, detect=detector) if name == "displacement" else Monitor
        records[name] = replay(getattr(args, name), name, factory)
    print(json.dumps(export(args.out, records), sort_keys=True))


if __name__ == "__main__":
    main()

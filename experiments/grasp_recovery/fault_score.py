"""Audit the conditional continuations independently of the eight full tasks."""
import argparse
import json
from pathlib import Path

import numpy as np

from experiments.grasp_recovery import faults, restaging, score
from experiments.grasp_recovery.fault_run import FaultPrefix


def audit(folder, fault):
    target = len(fault.actions)
    record = score.audit(folder, spec=fault.spec, fault=fault)
    summary, frames, _, monitoring = record
    alarms = [m["row"] for m in monitoring if m["state"] in ("suspect", "persistent")]
    summary.update(first_alarm_in_prefix=next((r for r in alarms if r < target), None),
                   first_alarm_after_fault=next((r for r in alarms if r >= target), None),
                   eligible_after_fault=[r for r in summary["eligible"] if r >= target])
    summary.update(fault_index=fault.record["index"], original_budget=fault.spec["step_limit"],
                   prefix_rows=target, available_after_fault=fault.record["remaining"])
    outcome = score.read(folder / "outcome.json")
    if (outcome["pair"] != fault.spec["pair"] or outcome["seed"] != fault.spec["seed"]
            or outcome["arm"] != folder.name):
        raise ValueError("continuation identity differs from its folder")
    if summary["success"] is None:
        return record
    events = score.lines(folder / "executor.jsonl")
    verified = [e for e in events if e["event"] == "verified_fault_prefix"]
    if not outcome.get("prefix_verified") or len(verified) != 1 or target not in frames:
        raise ValueError("terminal credited without passing the published handoff")
    runtime = score.read(folder / "runtime.json")
    if runtime["release"] != faults.RELEASE or runtime["versions"] != {"sapien": "3.0.0b1", "mplib": "0.2.1"}:
        raise ValueError("fault runtime provenance mismatch")
    fork = frames[target][1]
    claim = verified[0]
    if (claim["row"] != target or claim["sample_id"] != fault.record["sample_id"]
            or claim["observation"] != restaging.fingerprint(fork) or claim["physics"] != fork["env"]["physics_step"]
            or claim["remaining"] != fault.record["remaining"]):
        raise ValueError("missing or incompatible verified handoff event")
    with np.load(folder / "fault-reset.npz", allow_pickle=False) as data:
        faults.compare_state(data, fault.snapshot, initial=True)
    with np.load(folder / "fault-fork.npz", allow_pickle=False) as data:
        faults.check_checkpoint(fork["env"], data, fault.snapshot, index=fault.record["index"])
    before = [e for e in events if e["event"] == "intent" and e["row"] < target]
    after = [e for e in events if e["event"] == "intent" and e["row"] >= target]
    if ([e["row"] for e in before] != list(range(0, target, 32))
            or any(e["operation"] != "recorded_prefix" for e in before)
            or not after or any(e["operation"] == "recorded_prefix" for e in after)):
        raise ValueError("actions or intervention crossed the fault handoff")
    summary["policy_rows_after_fault"] = sum(e["rows"] for e in events if e["event"] == "receipt"
                                             and e["operation"] == "policy" and e["start_row"] >= target)
    summary["rows_after_fault"] = outcome["state"]["steps"] - target
    summary["elapsed_after_fault_s"] = (outcome["end_ns"]-claim["timestamp_ns"]) / 1e9
    summary["init_to_fork_s"] = (claim["timestamp_ns"]-outcome["first_observation_ns"]) / 1e9
    if not 0 < summary["rows_after_fault"] <= fault.record["remaining"]:
        raise ValueError("invalid remaining native budget")
    if not summary["policy_rows_after_fault"]:
        summary.update(success=None, status="terminal_without_policy_action")
    return record


def report(full, release, *, clips=False):
    pairs = {}
    totals = {a: dict(attempts=0, successes=0, total_s=0, unclosed=0, manual_resets=0) for a in "AB"}
    valid = rescues = harms = 0
    for index in faults.CASES:
        fault = FaultPrefix(release, index)
        pair = fault.spec["pair"]
        records = {}
        listing = {}
        for arm in "AB":
            folder = full / "fault-continuations" / pair / arm
            if (folder / "outcome.json").is_file():
                records[arm] = audit(folder, fault)
                summary = records[arm][0]
                if clips and summary["success"] is not None and summary["intervention"] is not None:
                    count, = [e["requested"] for e in score.lines(folder / "executor.jsonl")
                              if e["event"] == "intent" and e["operation"] == "restage"]
                    summary["intervention_video"] = score.clip(folder, summary["intervention"], count)
                listing[arm] = {k: v for k, v in summary.items()
                                if k not in ("policy_inputs", "intake_frame", "supplement_records")}
                t = totals[arm]
                t["attempts"] += 1
                t["successes"] += int(summary["success"] is True)
                for metric in ("total_s", "manual_resets"):
                    t[metric] += summary[metric]
            elif folder.exists():
                listing[arm] = {"status": "open_attempt"}
                totals[arm]["attempts"] += 1
                totals[arm]["unclosed"] += 1
                if (folder / "attempt.json").exists():
                    started = score.read(folder / "attempt.json")["start_ns"]
                    last = max(f.stat().st_mtime_ns for f in folder.iterdir() if f.is_file())
                    lower = max(0, last-started)/1e9
                    listing[arm]["elapsed_lower_bound_s"] = lower
                    totals[arm]["total_s"] += lower
        status, row = "incomplete" if listing else "not_attempted", None
        if len(records) == 2:
            status, row = score.common_prefix(records["A"], records["B"])
            if status == "matched":
                pair_root = full / "fault-continuations" / pair
                if score.read(pair_root / "A/runtime.json") != score.read(pair_root / "B/runtime.json"):
                    status, row = "runtime_differs", 0
            if status == "matched":
                valid += 1
                a, b = (records[side][0]["success"] for side in "AB")
                rescues += int(b and not a)
                harms += int(a and not b)
        pairs[pair] = dict(index=index, **listing, common_prefix=dict(status=status, row=row))
    for t in totals.values():
        if t["successes"] and not t["unclosed"]:
            t.update(seconds_per_success=t["total_s"]/t["successes"],
                     manual_resets_per_success=t["manual_resets"]/t["successes"])
    return dict(pairs=pairs, costs=totals, valid_pairs=valid, rescues=rescues, harms=harms,
                net_rescues=rescues-harms if valid else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--clips", action="store_true")
    args = parser.parse_args()
    print(json.dumps(report(args.full, args.release, clips=args.clips), indent=2, allow_nan=False))

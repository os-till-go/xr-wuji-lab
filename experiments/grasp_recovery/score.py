"""Audit completed pilot pairs, including the common prefix, receipts and all attempt costs."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import subprocess

import numpy as np

from experiments.grasp_recovery import pilot, restaging
from experiments.phase2 import audit_loop, paired_replay, pi05_policy
from experiments.phase2.robotwin_probe import digest

read = paired_replay.read


def lines(path, *, partial=False):
    records = []
    if path.exists():
        with path.open() as stream:
            for line in stream:
                try:
                    records.append(json.loads(line))
                except (ValueError, UnicodeError):
                    if partial:
                        break
                    raise
    return records


def audit(folder, *, spec=None, fault=None):
    outcome = read(folder / "outcome.json")
    if spec is None:
        spec = pilot.roster()[outcome["pair"]]
    incomplete = outcome["status"] != "native_terminal"
    monitor = lines(folder / "monitor.jsonl", partial=incomplete)
    events = lines(folder / "executor.jsonl", partial=incomplete)
    intervention = [e for e in events if e["event"] == "intent" and e["operation"] == "restage"]
    if len(intervention) > 1 or outcome["arm"] == "A" and intervention:
        raise ValueError("ownership conflict")
    skill = next(iter(intervention), None)
    alarm = next((m["row"] for m in monitor if m["state"] in ("suspect", "persistent")), None)
    summary = dict(status=outcome["status"], success=None, first_alarm=alarm,
                   eligible=[m["row"] for m in monitor if m["eligible"]],
                   intervention=skill["row"] if skill else None, requests=outcome["policy_requests"],
                   states=dict(Counter(m["state"] for m in monitor)), manual_resets=outcome["manual_resets"],
                   total_s=(outcome["end_ns"]-outcome["start_ns"])/1e9,
                   local_lift=None, video="episode.mp4" if (folder / "episode.mp4").is_file() else None,
                   video_index="video-rows.csv" if (folder / "video-rows.csv").is_file() else None,
                   withheld=lines(folder / "withheld.jsonl", partial=incomplete),
                   supplements=len(lines(folder / "supplement.jsonl", partial=incomplete)))
    if "first_observation_ns" in outcome:
        summary["from_observation_s"] = (outcome["end_ns"] - outcome["first_observation_ns"])/1e9
    if "error" in outcome:
        summary["error"] = outcome["error"]
    if "stop_cause" in outcome:
        summary["stop_cause"] = outcome["stop_cause"]
    if incomplete:
        return summary, {}, [], monitor
    summary["intake_frame"] = read(folder / "frame-intake.json")
    summary["supplement_records"] = lines(folder / "supplement.jsonl")
    rows = lines(folder / "actions.jsonl")
    frames = {}
    for path in sorted(folder.glob("frame-*.json")):
        label = path.stem.partition("-")[2]
        if label.isdigit():
            frame = read(path)
            frames[frame["env"]["steps"]] = int(label), frame
    end = outcome["state"]
    if not end["done"] or len(rows) != end["steps"] or frames[end["steps"]][1]["env"] != end:
        raise ValueError("inconsistent native outcome")
    if any(e["event"] in ("unknown_receipt", "unverified_skill") for e in events):
        raise ValueError("terminal reported across unresolved ownership")
    active = [e for e in events if e["event"] in ("intent", "receipt")]
    inputs = []
    trail = {0: frames[0][1]["measured"]}
    at = turns = 0
    if len(active) % 2 or len(frames) != len(active)//2+1:
        raise ValueError("incomplete dispatch evidence")
    for intent, receipt in zip(active[::2], active[1::2]):
        op = intent["operation"]
        after = receipt["end_row"]
        i, frame = frames[at]
        _, next_frame = frames[after]
        if (intent["event"] != "intent" or receipt["event"] != "receipt" or receipt["operation"] != op
                or intent["row"] != at or receipt["start_row"] != at or receipt["rows"] != after-at
                or intent["observation"] != restaging.fingerprint(frame)
                or receipt["start_physics"] != frame["env"]["physics_step"]
                or receipt["end_physics"] != next_frame["env"]["physics_step"]
                or receipt["status"] != ("terminal" if next_frame["env"]["done"] else "completed")):
            raise ValueError("intent/frame/receipt mismatch")
        if op == "policy":
            request = read(folder / f"request-{i}.json")
            reply = read(folder / f"reply-{i}.json")
            if (request["prompt"] != spec["instruction"] or reply["prompt"] != request["prompt"]
                    or request["seed"] != 42+turns or reply["seed"] != request["seed"]
                    or Path(request["frame"]).name != f"frame-{i}.npz" or reply["frame"] != f"frame-{i}.npz"
                    or reply["action_sha256"] != intent["action_sha256"] or not reply["images"]):
                raise ValueError("unexpected policy request")
            path = folder / reply["frame"]
            source = pi05_policy.observation(path, request["prompt"])
            if pi05_policy.observation_id(path, source) != reply["input_id"]:
                raise ValueError("policy reply bound to a different observation")
            for dispatched in rows[at:after]:
                trail[dispatched["env"]["steps"]] = dispatched["measured"]
            turns += 1
            inputs.append((at, reply["seed"], reply["images"], reply["action_sha256"], reply["token_sha256"]))
        elif op == "recorded_prefix" and fault is not None:
            reply = fault.audit_block(intent, frame, next_frame)
            for dispatched in rows[at:after]:
                trail[dispatched["env"]["steps"]] = dispatched["measured"]
        elif op == "restage":
            anchor = frames[intent["anchor_row"]][1]
            actions, planned_rows, selected = restaging.plan(frame, intent["side"], anchor, trail)
            if (intent["requested"] != planned_rows or selected != intent["historical_rows"]
                    or not any(
                    m["row"] == at and m["eligible"] and m["side"] == intent["side"]
                    and m["target"] == intent["target"] and m["anchor_row"] == intent["anchor_row"] for m in monitor)):
                raise ValueError("restaging without matching monitor decision")
            reply = dict(actions=actions.tolist(), action_sha256=digest(actions))
            if not next_frame["env"]["done"] and not any(
                    e["event"] == "handback" and e["row"] == after and e["target_visible"] is True
                    and e["observation"] == restaging.fingerprint(next_frame) for e in events):
                raise ValueError("missing handback on the fresh frame")
        else:
            raise ValueError("unknown writer")
        audit_loop.trace(rows[at:after], frame["env"], next_frame["env"], reply, count=intent["requested"])
        at = after
    if (at != len(rows) or turns != outcome["policy_requests"] or end["steps"] > spec["step_limit"]
            or set(m["row"] for m in monitor) != set(frames)-{at}):
        raise ValueError("outcome, monitor or budget mismatch")
    if skill:
        names = dict(red="block1", green="block2", blue="block3", left_can="object1", right_can="object2")
        obj = names[skill["target"]]
        threshold_z = frames[skill["row"]][1]["objects_xyz_wxyz"][obj][2]+0.025
        qualified = []
        for r in sorted(frames):
            if r <= skill["row"] + skill["requested"]:
                continue
            f = frames[r][1]
            xyz = np.asarray(f["objects_xyz_wxyz"][obj][:3])
            arm = f["measured"][skill["side"]]
            qualified.append(xyz[2] >= threshold_z and np.linalg.norm(xyz-arm["end_pose"][:3]) <= 0.10)
        summary["local_lift"] = any(a and b for a, b in zip(qualified, qualified[1:]))
    summary.update(success=end["success"], rows=end["steps"], physics_steps=end["physics_step"])
    summary["policy_inputs"] = inputs
    return summary, frames, rows, monitor


def common_prefix(a, b):
    sa, fa, ra, ma = a
    sb, fb, rb, mb = b
    if sa["success"] is None or sb["success"] is None:
        return "incomplete", None
    stop = sb["intervention"]
    length = stop if stop is not None else min(len(ra), len(rb))
    try:
        paired_replay.verify_frame(sa["intake_frame"], sb["intake_frame"])
    except ValueError as exc:
        return str(exc), 0
    def samples(result):
        summary, _, _, monitor = result
        return ({e["row"]: e for e in monitor}, {e["row"]: e for e in summary["supplement_records"]},
                {record[0]: record for record in summary["policy_inputs"]})
    am, ar, ap = samples(a)
    bm, br, bp = samples(b)
    for row in range(length+1):
        if row:
            if row > min(len(ra), len(rb)):
                return "native_length", row
            if ra[row-1] != rb[row-1]:
                return "native_action_or_receipt", row
        if row in fa or row in fb:
            if row not in fa or row not in fb:
                return "observation_schedule", row
            try:
                paired_replay.verify_frame(fa[row][1], fb[row][1])
            except ValueError as exc:
                return str(exc), row
        if ar.get(row) != br.get(row):
            return "supplementary_observation", row
        if am.get(row) != bm.get(row):
            return "monitor", row
        if row < length and ap.get(row) != bp.get(row):
            return "policy_input", row
    if stop is None and len(ra) != len(rb):
        return "native_length", length
    return "matched", length


def clip(folder, row, duration):
    with (folder / "video-rows.csv").open() as src:
        matches = [int(e["video_frame"]) for e in csv.DictReader(src)
                   if max(0, row-32) <= int(e["native_row"]) <= row+duration+64]
    if not matches:
        raise ValueError("intervention absent from video index")
    out = folder / "first-intervention.mp4"
    if not out.exists():
        subprocess.run(["ffmpeg", "-loglevel", "error", "-nostdin", "-ss", str(min(matches)/12),
                        "-i", str(folder / "episode.mp4"), "-frames:v", str(len(matches)), "-an",
                        "-c:v", "libx264", "-threads", "1", str(out)], check=True)
    return out.name


def cohort(root, *, clips=False):
    pairs = {}
    unfinished = []
    totals = {arm: dict(attempts=0, successes=0, total_s=0, unclosed=0, manual_resets=0) for arm in "AB"}
    rescues = harms = valid = 0
    for name in pilot.roster():
        records = {}
        for arm in "AB":
            folder = root / name / arm
            if not (folder / "outcome.json").exists():
                if folder.is_dir():
                    bounds = {}
                    if (folder / "attempt.json").exists():
                        start = read(folder / "attempt.json")
                        last_write = max(f.stat().st_mtime_ns for f in folder.iterdir() if f.is_file())
                        lower = max(0, last_write-start["start_ns"])/1e9
                        bounds = dict(elapsed_lower_bound_s=lower)
                        totals[arm]["total_s"] += lower
                    totals[arm]["attempts"] += 1
                    totals[arm]["unclosed"] += 1
                    unfinished.append(dict(pair=name, arm=arm, status="open_attempt", **bounds))
                continue
            records[arm] = audit(folder)
            info = records[arm][0]
            if clips and info["success"] is not None and info["intervention"] is not None:
                duration, = [e["requested"] for e in lines(folder / "executor.jsonl")
                             if e["event"] == "intent" and e["operation"] == "restage"]
                info["intervention_video"] = clip(folder, info["intervention"], duration)
            t = totals[arm]
            t["attempts"] += 1
            t["successes"] += int(info["success"] is True)
            for metric in ("total_s", "manual_resets"):
                t[metric] += info[metric]
        started = records or any(job["pair"] == name for job in unfinished)
        check = dict(status="incomplete" if started else "not_attempted", row=None)
        if len(records) == 2:
            check["status"], check["row"] = common_prefix(records["A"], records["B"])
            if check["status"] == "matched":
                valid += 1
                a, b = [records[s][0]["success"] for s in "AB"]
                rescues += int(b and not a)
                harms += int(a and not b)
        pairs[name] = dict(prefix=check, **{arm: {k: v for k, v in r[0].items() if k not in ("policy_inputs", "intake_frame", "supplement_records")}
                                            for arm, r in records.items()})
    for t in totals.values():
        if t["successes"] and not t["unclosed"]:
            t.update(seconds_per_success=t["total_s"]/t["successes"],
                     manual_resets_per_success=t["manual_resets"]/t["successes"])
    return dict(pairs=pairs, costs=totals, open_attempts=unfinished, valid_pairs=valid, rescues=rescues, harms=harms,
                net_rescues=rescues-harms if valid else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--clips", action="store_true")
    opts = parser.parse_args()
    print(json.dumps(cohort(opts.root, clips=opts.clips), indent=2, allow_nan=False))

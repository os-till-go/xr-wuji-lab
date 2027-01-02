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


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def audit(folder):
    outcome = read(folder / "outcome.json")
    spec = pilot.roster()[outcome["pair"]]
    monitor = lines(folder / "monitor.jsonl")
    events = lines(folder / "executor.jsonl")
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
                   withheld=lines(folder / "withheld.jsonl"),
                   supplements=len(lines(folder / "supplement.jsonl")))
    if "first_observation_ns" in outcome:
        summary["from_observation_s"] = (outcome["end_ns"] - outcome["first_observation_ns"])/1e9
    if "error" in outcome:
        summary["error"] = outcome["error"]
    rows = lines(folder / "actions.jsonl")
    frames = {}
    for path in sorted(folder.glob("frame-*.json")):
        label = path.stem.partition("-")[2]
        if label.isdigit():
            frame = read(path)
            frames[frame["env"]["steps"]] = int(label), frame
    if outcome["status"] != "native_terminal":
        return summary, frames, rows, monitor
    end = outcome["state"]
    if not end["done"] or len(rows) != end["steps"] or frames[end["steps"]][1]["env"] != end:
        raise ValueError("inconsistent native outcome")
    if any(e["event"] in ("unknown_receipt", "unverified_skill") for e in events):
        raise ValueError("terminal reported across unresolved ownership")
    active = [e for e in events if e["event"] in ("intent", "receipt")]
    inputs = []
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
            turns += 1
            inputs.append((at, reply["seed"], reply["images"], reply["action_sha256"], reply["token_sha256"]))
        elif op == "restage":
            anchor = frames[intent["anchor_row"]][1]
            actions = restaging.skill_actions(frame, intent["side"], anchor)
            if intent["requested"] != restaging.SKILL_ROWS or not any(
                    m["row"] == at and m["eligible"] and m["side"] == intent["side"]
                    and m["target"] == intent["target"] and m["anchor_row"] == intent["anchor_row"] for m in monitor):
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
            if r <= skill["row"] + restaging.SKILL_ROWS:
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
    for row in sorted((set(fa) | set(fb)) & set(range(length+1))):
        if row not in fa or row not in fb:
            return "observation_schedule", row
        try:
            paired_replay.verify_frame(fa[row][1], fb[row][1])
        except ValueError as exc:
            return str(exc), row
    for index, (left, right) in enumerate(zip(ra[:length], rb[:length]), 1):
        if left != right:
            return "native_action_or_receipt", index
    if length > min(len(ra), len(rb)) or stop is None and len(ra) != len(rb):
        return "native_length", min(len(ra), len(rb))
    for key, ls, rs in (("monitor", ma, mb), ("policy_input", sa["policy_inputs"], sb["policy_inputs"])):
        def by_row(events):
            if key == "monitor":
                return {e["row"]: e for e in events if e["row"] <= length}
            return {e[0]: e for e in events if e[0] < length}
        left, right = by_row(ls), by_row(rs)
        for row in sorted(set(left) | set(right)):
            if left.get(row) != right.get(row):
                return key, row
    return "matched", length


def clip(folder, row):
    with (folder / "video-rows.csv").open() as src:
        matches = [int(e["video_frame"]) for e in csv.DictReader(src)
                   if max(0, row-32) <= int(e["native_row"]) <= row+restaging.SKILL_ROWS+64]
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
    totals = {arm: dict(attempts=0, successes=0, total_s=0, manual_resets=0) for arm in "AB"}
    rescues = harms = valid = 0
    for name in pilot.roster():
        records = {}
        for arm in "AB":
            folder = root / name / arm
            if not (folder / "outcome.json").exists():
                if folder.is_dir():
                    unfinished.append(dict(pair=name, arm=arm, status="open_attempt"))
                continue
            records[arm] = audit(folder)
            info = records[arm][0]
            if clips and info["intervention"] is not None:
                info["intervention_video"] = clip(folder, info["intervention"])
            t = totals[arm]
            t["attempts"] += 1
            t["successes"] += int(info["success"] is True)
            for metric in ("total_s", "manual_resets"):
                t[metric] += info[metric]
        check = dict(status="not_attempted" if not records else "incomplete", row=None)
        if len(records) == 2:
            check["status"], check["row"] = common_prefix(records["A"], records["B"])
            if check["status"] == "matched":
                valid += 1
                a, b = [records[s][0]["success"] for s in "AB"]
                rescues += int(b and not a)
                harms += int(a and not b)
        pairs[name] = dict(prefix=check, **{arm: {k: v for k, v in r[0].items() if k != "policy_inputs"}
                                            for arm, r in records.items()})
    for t in totals.values():
        if t["successes"]:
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

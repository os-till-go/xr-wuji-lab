"""Offline RoboTwin audit. Run in the formal evidence directory, no simulator required."""
import hashlib
import json
import math
from pathlib import Path


def rows(name):
    with open(name, encoding="utf8") as stream:
        for line in stream:
            yield json.loads(line)


def misses(state, action):
    arm = state["arm"]
    failed = []
    if "target_pose" in action:
        pose = arm["end_pose"]
        goal = action["target_pose"]
        cosine = abs(sum(x*y for x, y in zip(goal[3:], pose[3:], strict=True)))
        cosine /= math.hypot(*goal[3:]) * math.hypot(*pose[3:])
        if math.dist(goal[:3], pose[:3]) > .001:
            failed.append("position")
        if 2 * math.acos(min(1, cosine)) > .02:
            failed.append("rotation")
    opening = action["positions"][0] if "positions" in action else action.get("gripper")
    if opening is not None and abs(arm["gripper"] - opening) > .001:
        failed.append("opening")
    return failed


def windows(targets, judgments, last):
    """Measure uninterrupted time in tolerance up to each recorded boundary."""
    trace = iter(rows("trace.jsonl"))
    print("ordinal steps first_hit_offset final_streak has_judgment final_misses")
    for index, (start, actions) in enumerate(targets):
        end = targets[index+1][0] if index+1 < len(targets) else last
        if start == end:
            print(index+1, 0, "-", 0, "no_steps")
            continue
        if not actions or end < start or (end != last and end not in judgments):
            raise ValueError("Unexpected target boundary")
        first = None
        streak = 0
        for offset in range(1, end-start+1):
            step, left, right = next(trace)
            if step != start + offset:
                raise ValueError("Trace misalignment")
            states = {"left": left, "right": right}
            failed = []
            for target in actions:
                side = target["instance_id"].split(".")[0]
                failed.extend(side + "." + key for key in misses(states[side], target["action"]))
            if not failed:
                first = first or offset
                streak += 1
            else:
                streak = 0
        print(index+1, end-start, first, streak, end in judgments, ",".join(failed) or "-")


def audit():
    files = {"trace.jsonl", "targets.jsonl", "judgments.jsonl", "events-257.json",
             "runtime/rap/adapters/robotwin/channel.py", "runtime/rap/adapters/pose.py",
             "runtime/rap/adapters/robotwin/worker.py"}
    for line in Path("archive-257/sha256").read_text().splitlines():
        digest, path = line.split(maxsplit=1)
        name = path.removeprefix("formal/")
        if name in files:
            if hashlib.sha256(Path(name).read_bytes()).hexdigest() != digest:
                raise ValueError(f"Archive mismatch: {name}")
            files.remove(name)
    if files:
        raise ValueError(f"Missing hashes: {files}")

    targets = list(rows("targets.jsonl"))
    judgments = {j["physics_step"]: j for j in rows("judgments.jsonl")}
    expected = 1
    for step, *arms in rows("trace.jsonl"):
        if step != expected:
            raise ValueError(f"Trace gap at {expected}")
        expected += 1

    windows(targets, judgments, step)
    start, actions = targets[-1]
    if max(judgments) != start or step <= start:
        raise ValueError("Expected a partial tail after the last judgment")
    print("targets, judgments, positive judgments, tail steps:", len(targets),
          len(judgments), sum(j["success"] for j in judgments.values()), step - start)
    for side, state in zip(("left", "right"), arms, strict=True):
        target = next(a["action"]["target_pose"] for a in actions if a["instance_id"] == side)
        pose = state["arm"]["end_pose"]
        cosine = abs(sum(x*y for x, y in zip(target[3:], pose[3:], strict=True)))
        cosine /= math.hypot(*target[3:]) * math.hypot(*pose[3:])
        print(side, "mm", 1000 * math.dist(target[:3], pose[:3]),
              "rad", 2 * math.acos(min(1, cosine)))

    events = {r["event"]["seq"]: r["event"] for r in
              json.loads(Path("events-257.json").read_bytes())["records"] if "event" in r}
    for seq in (239, 241, 242, 248):
        event = events[seq]
        print(seq, event["type"], (event["time"] - events[239]["time"]) / 1000)


if __name__ == "__main__":
    audit()

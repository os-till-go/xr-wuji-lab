"""Offline RoboTwin audit. Run in the formal evidence directory, no simulator required."""
import hashlib
import json
import math
from pathlib import Path


def rows(name):
    with open(name, encoding="utf8") as stream:
        for line in stream:
            yield json.loads(line)


def audit():
    files = {"trace.jsonl", "targets.jsonl", "judgments.jsonl", "events-257.json",
             "runtime/rap/adapters/robotwin/channel.py"}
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

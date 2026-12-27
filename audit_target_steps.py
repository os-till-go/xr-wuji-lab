"""Measure physics advancement between target records in a closed XR episode."""
import argparse
import json
from collections import Counter
from pathlib import Path


def summarize(targets, judgments, final_step):
    starts = [step for step, actions in targets]
    if not starts or starts[0] != 0:
        raise ValueError("Expected targets starting at reset")
    ends = starts[1:] + [final_step]
    if any(end < start for start, end in zip(starts, ends)):
        raise ValueError("Non-monotonic physics steps")
    boundaries = {j["physics_step"] for j in judgments}
    if boundaries != set(ends) - {0} or len(boundaries) != len(judgments):
        raise ValueError("Judgment and target boundaries disagree")

    stationary = Counter()
    longest = streak = 0
    for (start, actions), end in zip(targets, ends):
        if start == end:
            sides = sorted({a["instance_id"] for a in actions})
            stationary["+".join(sides)] += 1
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0
    return dict(records=len(starts), physics_steps=final_step,
                zero_delta=dict(stationary), longest_zero_streak=longest,
                success=judgments[-1]["success"])


def read_lines(path):
    with path.open(encoding="utf8") as stream:
        for line in stream:
            yield json.loads(line)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal", type=Path)
    folder = parser.parse_args().formal
    last = 0
    for step, *_ in read_lines(folder / "trace.jsonl"):
        if step != last + 1:
            raise ValueError(f"Trace gap after {last}")
        last = step
    print(json.dumps(summarize(list(read_lines(folder / "targets.jsonl")),
                               list(read_lines(folder / "judgments.jsonl")), last)))

"""Compare the three B01 instructions with identical images, state and noise."""
import argparse
import json
from pathlib import Path

from experiments.phase2 import pi05_policy, recovery, reopen_probe
from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json


def compare(model, source, previous, out):
    frame = source / f"frame-{recovery.FORK}.npz"
    rows = []
    images = read(source / f"reply-{recovery.FORK}.json")["images"]
    for seed in (56, 57, 58):
        results = {}
        tokens = set()
        for mode, prompt in recovery.PROMPTS.items():
            reply = pi05_policy.infer(model, frame, prompt, seed)
            write_json(out / f"{mode}-{seed}.json", reply)
            if (reply["device"] != "cpu" or reply["frame"] != frame.name or not images
                    or reply["images"] != images or reply["seed"] != seed or reply["prompt"] != prompt):
                raise ValueError("unexpected policy input")
            tokens.add(reply["token_sha256"])
            results[mode] = reopen_probe.measure(reply)
            if mode == "open":
                recovery.verify_repeat(read(previous / f"open-{seed}.json"), reply)
        if len(tokens) != len(recovery.PROMPTS):
            raise ValueError("recovery instructions encoded identically")
        rows.append(dict(seed=seed, results=results))
    return dict(diagnostic_only=True, frame=recovery.FORK, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("source", "objects", "previous", "checkpoint", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    recovery.validate_source(args.source, args.objects)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    result = compare(pi05_policy.load(args.checkpoint.resolve(), "cpu"), args.source, args.previous, args.out)
    write_json(args.out / "summary.json", result)
    print(json.dumps(result))

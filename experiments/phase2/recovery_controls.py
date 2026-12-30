"""Compare the three B01 instructions with identical images, state and noise."""
import argparse
import json
from pathlib import Path

from experiments.phase2 import pi05_policy, recovery, reopen_probe
from experiments.phase2.paired_replay import read
from experiments.phase2.review_run import audit_fixed
from experiments.phase2.robotwin_probe import write_json


def validate_success(source):
    result = audit_fixed(source)
    fork = read(source / f"frame-{recovery.FORK}.json")
    if ((result["case"], result["mode"], result["rows"], result["success"]) != ("B01", "task", 457, True)
            or fork["env"]["steps"] != 448 or fork["env"]["done"]):
        raise ValueError("expected the audited B01 task success")


def compare(model, source, previous, out):
    frame = source / f"frame-{recovery.FORK}.npz"
    rows = []
    reference = read(source / f"reply-{recovery.FORK}.json")
    images = reference["images"]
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
            if previous is None and mode == "task" and seed == 56:
                recovery.verify_repeat(reference, reply)
            if previous is not None and mode == "open":
                recovery.verify_repeat(read(previous / f"open-{seed}.json"), reply)
        if len(tokens) != len(recovery.PROMPTS):
            raise ValueError("recovery instructions encoded identically")
        rows.append(dict(seed=seed, results=results))
    return dict(diagnostic_only=True, frame=recovery.FORK, rows=rows,
                condition="success" if previous is None else "miss")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("source", "checkpoint", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--previous", type=Path, help="prior open-only predictions at the missed grasp")
    group.add_argument("--success", action="store_true", help="control at row 448 of the successful fixed task")
    parser.add_argument("--objects", type=Path)
    args = parser.parse_args()
    if args.success:
        validate_success(args.source)
    elif args.objects:
        recovery.validate_source(args.source, args.objects)
    else:
        parser.error("--previous needs --objects")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    result = compare(pi05_policy.load(args.checkpoint.resolve(), "cpu"), args.source, args.previous, args.out)
    write_json(args.out / "summary.json", result)
    print(json.dumps(result))

"""CPU-only check of decoded gripper commands at two frozen B01 observations."""
import argparse
import json
from pathlib import Path

import numpy as np

from experiments.phase2 import pi05_policy as policy
from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json

PROMPTS = {
    "open": "Open the left gripper fully and keep it open.",
    "closed": "Keep the left gripper closed.",
}


def measure(reply):
    raw = policy.verified_actions(reply)[:, 6]
    bounded = np.clip(raw, 0., 1.)
    return dict(min_raw=float(raw.min()), max_raw=float(raw.max()), max_open=float(bounded.max()),
                final_open=float(bounded[-1]))


def run(model, folder, predictions, out):
    positive = predictions is None
    index = 3 if positive else 14
    frame = folder / f"frame-{index}.npz"
    record = read(frame.with_suffix(".json"))
    if record["case"] != "B01" or record["env"]["steps"] != index * 32 or record["env"]["done"]:
        raise ValueError("unexpected B01 frame")
    if positive:
        ref = read(folder / "reply-3.json")
        if (measure(ref)["max_open"] < 0.8 or record["native"][6] > 0.01
                or read(folder / "frame-4.json")["measured"]["left"]["gripper"] < 0.8):
            raise ValueError("expected a verified opening transition")
    else:
        if record["measured"]["left"]["gripper"] != 0:
            raise ValueError("expected closed left gripper after the missed grasp")
        ref = read(predictions / "gpt.json")
    policy.verified_actions(ref)
    if ref["frame"] != frame.name or ref["seed"] != 42 + index or ref["device"] != "cpu" or not ref["images"]:
        raise ValueError("unexpected reference prediction")
    control = policy.infer(model, frame, ref["prompt"], ref["seed"])
    write_json(out / "control.json", control)
    policy.verified_actions(control)
    if any(control[k] != ref[k] for k in ("images", "token_sha256", "action_sha256")):
        raise ValueError("CPU replay did not reproduce the reference")
    rows = []
    for seed in ((45, 56, 57, 58) if positive else (56, 57, 58)):
        results = {}
        for name, prompt in PROMPTS.items():
            result = policy.infer(model, frame, prompt, seed)
            write_json(out / f"{name}-{seed}.json", result)
            if (result["prompt"] != prompt or result["images"] != ref["images"] or result["seed"] != seed):
                raise ValueError("different input")
            results[name] = result
        a, b = results.values()
        if a["token_sha256"] == b["token_sha256"]:
            raise ValueError("prompt did not reach the policy")
        row = dict(seed=seed, open=measure(a), closed=measure(b), **policy.difference(a, b))
        if positive:
            original = control if seed == ref["seed"] else policy.infer(model, frame, ref["prompt"], seed)
            if original["images"] != ref["images"] or original["token_sha256"] != ref["token_sha256"]:
                raise ValueError("original prompt or image drift")
            if original is not control:
                write_json(out / f"original-{seed}.json", original)
            row["original"] = measure(original)
        rows.append(row)
    return dict(diagnostic_only=True, frame=index, control=measure(control), rows=rows, initial_command=record["native"][6])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--predictions", type=Path, help="missed-grasp predictions for frame 14")
    mode.add_argument("--positive", action="store_true", help="use frame 3 of the audited B01 success")
    for option in ("checkpoint", "frame-dir", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    summary = run(policy.load(args.checkpoint.resolve(), "cpu"), args.frame_dir, args.predictions, args.out)
    write_json(args.out / "summary.json", summary)
    print(json.dumps(summary))

"""Compare π0.5 predictions for paired, verified XR instructions. No simulator or action dispatch."""
import argparse
import json
from pathlib import Path

from experiments.phase2 import audit_probes, pi05_policy
from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json


def predict(policy, frame, seed, first, second, out):
    predictions = []
    for source, prompt in (("gpt", first), ("rua", second), ("repeat", first)):
        result = pi05_policy.infer(policy, frame, prompt, seed)
        write_json(out / f"{source}.json", result)
        pi05_policy.verified_actions(result)
        if (result["frame"], result["prompt"], result["seed"]) != (frame.name, prompt, seed):
            raise ValueError("policy input mismatch")
        predictions.append(result)
    a, b, repeat = predictions
    if not a["images"] or any(p["images"] != a["images"] for p in predictions):
        raise ValueError("different preprocessed images")
    for field in ("token_sha256", "action_sha256"):
        if a[field] != repeat[field] or (first == second and a[field] != b[field]):
            raise ValueError("repeated policy inference drifted")
    delta = pi05_policy.difference(a, b)
    if a["token_sha256"] == b["token_sha256"] and delta["changed_max"]:
        raise ValueError("identical token inputs produced different actions")
    return dict(same_prompt=first == second, same_tokens=a["token_sha256"] == b["token_sha256"],
                repeat_max=pi05_policy.difference(a, repeat)["changed_max"],
                joint_max_rad=delta["joint_max_rad"], gripper_max=delta["gripper_max"])


def check_frame(frozen, gpt, rua, i):
    for suffix in ("json", "npz"):
        name = f"frame-{i}.{suffix}"
        original = (frozen / name).read_bytes()
        if any((folder / name).read_bytes() != original for folder in (gpt, rua)):
            raise ValueError("different frozen policy inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "gpt", "gpt-objects", "rua", "rua-objects", "provider", "checkpoint", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    policy = None
    for index, label in enumerate(("start", "miss", "stuck", "done")):
        frozen, gpt, rua = (folder / label for folder in (args.frozen, args.gpt, args.rua))
        probe = read(frozen / "probe.json")
        report = audit_probes.compare(probe, gpt, args.gpt_objects, rua, args.rua_objects, args.provider, index)
        out = args.out / label
        out.mkdir(mode=0o700)
        report["prediction"] = None
        if not probe["final"] and report["gpt"]["op"] == report["rua"]["op"] == "execute":
            i = probe["frame"]
            check_frame(frozen, gpt, rua, i)
            first, second = (read(folder / f"decision-{i}.json")["instruction"] for folder in (gpt, rua))
            if policy is None:
                policy = pi05_policy.load(args.checkpoint.resolve(), "cpu")
            report["prediction"] = predict(policy, frozen / f"frame-{i}.npz", 42 + i, first, second, out)
        write_json(out / "summary.json", report)
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()

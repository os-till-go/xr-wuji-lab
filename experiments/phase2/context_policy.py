"""Offline sensitivity to task-only replies. Never change the XR decision or dispatch actions."""
import argparse
import json
from pathlib import Path
import re

from experiments.phase2 import audit_probes, brain, pi05_policy, policy_probes, rua_context
from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json


def inspect_reply(reply, probe):
    """Allow one exact Markdown JSON block for offline analysis only."""
    if reply["finish"] != "stop":
        return "truncated", None
    text = reply["text"]
    block = re.fullmatch(r"```json\r?\n(.*)\r?\n```", text.strip(), re.DOTALL)
    try:
        value = brain.decision(block[1] if block else text, probe["frame"])
    except ValueError:
        return "invalid", None
    if probe["final"] and value["op"] != "stop":
        return "invalid_terminal", None
    return "json_block" if block else "json", value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "gpt", "gpt-objects", "rua", "rua-objects", "provider", "context", "checkpoint", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    policy = None
    for index, label in enumerate(("start", "miss", "stuck", "done")):
        frozen, gpt, rua = (folder / label for folder in (args.frozen, args.gpt, args.rua))
        probe = read(frozen / "probe.json")
        baseline = audit_probes.compare(probe, gpt, args.gpt_objects, rua, args.rua_objects, args.provider, index)
        reply = read(args.context / f"{label}-task.json")
        if (any(reply[k] != v for k, v in probe.items()) or reply["mode"] != "task"
                or reply["op"] != rua_context.classify(reply, probe)):
            raise ValueError("wrong context or mismatched decision")
        kind, value = inspect_reply(reply, probe)
        out = args.out / label
        out.mkdir(mode=0o700)
        report = dict(probe, context="task", original_xr_op=baseline["rua"]["op"], strict_task_op=reply["op"],
                      format=kind, offline_task_op=value["op"] if value else None, prediction=None)
        if (not probe["final"] and baseline["gpt"]["op"] == "execute" and value and value["op"] == "execute"):
            i = probe["frame"]
            policy_probes.check_frame(frozen, gpt, rua, i)
            prompt = read(gpt / f"decision-{i}.json")["instruction"]
            if policy is None:
                policy = pi05_policy.load(args.checkpoint.resolve(), "cpu")
            report["prediction"] = policy_probes.predict(
                policy, frozen / f"frame-{i}.npz", 42 + i, prompt, value["instruction"], out)
        write_json(out / "summary.json", report)
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()

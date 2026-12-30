"""Offline RUA-R1 context controls for audited XR decision probes, with no XR or policy service."""
import argparse
import json
from pathlib import Path

from experiments.phase2 import audit_probes, brain, rua_local
from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json


def variant(request, items, mode):
    audit_probes.check_request(request, items)
    result = dict(request)
    del result["tools"]
    if mode == "task":
        parts = [items[0]] + [dict(type="image_url", image_url=dict(url="data:image/png;base64," + item["data"]))
                              for item in items[1:]]
        result["messages"] = [dict(role="user", content=parts)]
    elif mode != "no_tools":
        raise ValueError("unknown context control")
    audit_probes.check_request(result, items)
    return result


def classify(reply, probe):
    if reply["finish"] != "stop":
        return "truncated"
    try:
        value = brain.decision(reply["text"], probe["frame"])
    except ValueError:
        return "invalid"
    if probe["final"] and value["op"] != "stop":
        return "invalid_terminal"
    return value["op"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("checkpoint", "manifest", "provider", "frozen", "rua", "rua-objects", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--gpus", type=int, choices=(1, 2, 3))
    args = parser.parse_args()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    rua_local.verify_checkpoint(args.checkpoint, read(args.manifest))
    model, processor = rua_local.load_model(args.checkpoint, args.gpus)
    for i, label in enumerate(("start", "miss", "stuck", "done")):
        probe = read(args.frozen / label / "probe.json")
        items, text, _ = audit_probes.check_session(args.rua / label, args.rua_objects, rua_local.MODEL, probe)
        original = read(args.provider / f"reply-{i}.json")
        if original["text"] != text or original["finish"] != "stop":
            raise ValueError("unmatched provider reply")
        request = read(args.provider / f"request-{i}.json")
        for mode in (("no_tools", "task") if i == 0 else ("task",)):
            if (args.out / "STOP").exists():
                raise InterruptedError("stopped before next generation")
            modified = variant(request, items, mode)
            reply = rua_local.generate(model, processor, modified)
            op = classify(reply, probe)
            write_json(args.out / f"{label}-{mode}.json", dict(probe, **reply, mode=mode, op=op))
            print(json.dumps(dict(label=label, mode=mode, op=op, same_answer=text == reply["text"],
                                  **{k: v for k, v in reply.items() if k != "text"})), flush=True)


if __name__ == "__main__":
    main()

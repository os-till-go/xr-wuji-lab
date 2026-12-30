"""Check both XR decision traces and the RUA provider exchange against one frozen input."""
import argparse
import hashlib
import json
from pathlib import Path

from experiments.phase2 import brain, rua_local
from experiments.phase2.paired_replay import read

GPT = "aws/gpt-6.2-astra"


def check_preset(gpt_meta, rua_meta, request):
    preset = gpt_meta.get("preset", "xr-brain")
    if preset not in ("xr-brain", "lab-decision") or rua_meta.get("preset", "xr-brain") != preset:
        raise ValueError("different or unsupported decision presets")
    if preset == "lab-decision":
        patch = read(Path(__file__).with_name("decision-preset.json"))
        persona, = patch[-1]["insert"][0]["config"]["plugins"]
        system = dict(role="system", content=persona["config"]["prefix"])
        if (request.get("tools") or request["messages"][0] != system
                or any(m["role"] != "user" for m in request["messages"][1:])
                or "xr-robotwin" in str(request["messages"])):
            raise ValueError("unexpected tool or context on the decision-only route")
    return preset


def check_request(request, items):
    if request["model"] != rua_local.MODEL or request["stream"] is not True:
        raise ValueError("unexpected provider request")
    messages = request["messages"]
    rua_local.decode_messages(messages)
    camera_message, = [m for m in messages if isinstance(m["content"], list)
                       and any(x["type"] == "image_url" for x in m["content"])]
    parts = camera_message["content"]
    images = [x["image_url"]["url"] for x in parts if x["type"] == "image_url"]
    if (camera_message["role"] != "user" or parts[0] != items[0]
            or images != ["data:image/png;base64," + x["data"] for x in items[1:]]):
        raise ValueError("provider received different feedback text, images or camera order")


def check_session(folder, objects, model, probe):
    index = probe["frame"]
    items = read(folder / f"input-{index}.json")["content"]
    encoded = json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
    if (probe != read(folder / "probe.json") or read(folder / "session.json")["model"] != model
            or read(folder / f"accepted-{index}.json")["accepted"] is not True
            or hashlib.sha256(encoded).hexdigest() != probe["content_sha256"]):
        raise ValueError("session or input mismatch")
    text = brain.verify_turn(read(folder / f"events-{index}.json"), items, model, objects)
    report_path = folder / "report.json"
    decision_path = folder / f"decision-{index}.json"
    try:
        value = brain.decision(text, index)
    except ValueError:
        if report_path.exists() or decision_path.exists():
            raise ValueError("invalid answer was accepted")
        return items, text, dict(op="invalid")
    if value != read(decision_path):
        raise ValueError("decision differs from XR response")
    if probe["final"] and value["op"] != "stop":
        if report_path.exists():
            raise ValueError("non-stop terminal answer was accepted")
        return items, text, dict(op="invalid_terminal")
    report = read(report_path)
    if report != dict(probe, op=value["op"], model=model, elapsed_s=report["elapsed_s"]):
        raise ValueError("mismatched decision report")
    return items, text, dict(op=value["op"], elapsed_s=report["elapsed_s"])


def compare(probe, gpt, gpt_objects, rua, rua_objects, provider, index):
    g_items, _, g = check_session(gpt, gpt_objects, GPT, probe)
    r_items, text, r = check_session(rua, rua_objects, rua_local.MODEL, probe)
    if g_items != r_items:
        raise ValueError("different submissions")
    request = read(provider / f"request-{index}.json")
    preset = check_preset(read(gpt / "session.json"), read(rua / "session.json"), request)
    check_request(request, r_items)
    reply = read(provider / f"reply-{index}.json")
    if reply["finish"] != "stop" or reply["text"] != text:
        raise ValueError("truncated or altered model answer")
    return dict(probe, gpt=g, rua=r, preset=preset, tools=len(request.get("tools", [])), generation_s=reply["elapsed_s"],
                prompt_tokens=reply["prompt_tokens"], completion_tokens=reply["completion_tokens"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "gpt", "gpt-objects", "rua", "rua-objects", "provider"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--index", type=int, choices=range(4), required=True)
    args = parser.parse_args()
    print(json.dumps(compare(read(args.frozen / "probe.json"), args.gpt, args.gpt_objects,
                             args.rua, args.rua_objects, args.provider, args.index)))

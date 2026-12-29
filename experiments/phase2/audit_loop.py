"""Read-only audit of a completed XR decision and native policy diagnostic."""
import argparse
import json
from pathlib import Path

import cases
from experiments.phase2.brain import content, decision, verify_turn
from experiments.phase2.pi05_policy import validate_actions
from experiments.phase2.robotwin_probe import digest


def trace(rows, before, after, reply):
    actions = validate_actions(reply["actions"])
    if digest(actions) != reply["action_sha256"]:
        raise ValueError("policy actions changed")
    if (not rows or len(rows) > 32 or len(rows) != after["steps"] - before["steps"]
            or (len(rows) != 32 and not after["done"])):
        raise ValueError("unexpected dispatch count")
    state = before
    for action, row in zip(actions.tolist(), rows):
        result = row["env"]
        checks = row["checks"]
        if (state["done"] or row["action"] != action or result["steps"] != state["steps"] + 1
                or not checks or [n for n, _ in checks] != list(range(state["physics_step"] + 1,
                                                                    result["physics_step"] + 1))
                or any(ok for _, ok in checks[:-1]) or checks[-1][1] != result["success"]):
            raise ValueError("non-contiguous motion, mismatched command or judge")
        state = result
    if state != after:
        raise ValueError("inconsistent feedback")


def audit(folder, objects, budget):
    def read(name):
        return json.loads((folder / name).read_text())

    session = read("session.json")
    record = read("frame-0.json")
    spec = cases.select(record["case"])
    cases.verify_start(spec, record["env"])
    rows = [json.loads(s) for s in (folder / "actions.jsonl").read_text().splitlines()]
    previous = None
    requests = set()
    terminal = read("terminal.json")
    for i in range(budget + 1):
        state = record["env"]
        final = i == budget or state["done"]
        request = read(f"input-{i}.json")
        if (request["sessionId"] != session["session"] or request["requestId"] in requests
                or read(f"accepted-{i}.json").get("accepted") is not True
                or request["content"] != content(spec, folder, i, previous, final)):
            raise ValueError("unmatched or duplicate Brain input")
        requests.add(request["requestId"])
        text = verify_turn(read(f"events-{i}.json"), request["content"], session["model"], objects)
        step = decision(text, i)
        if step != read(f"decision-{i}.json"):
            raise ValueError("decision changed")
        if step["op"] == "stop":
            reason = "done" if state["done"] else "probe_limit" if final else "brain_stop"
            if (state != terminal["state"] or not terminal["policy_exited"] or len(rows) != state["steps"]
                    or read("STOP")["cause"] != reason or len(list(folder.glob("request-*.json"))) != i
                    or len(list(folder.glob("input-*.json"))) != i + 1):
                raise ValueError("unconfirmed stop or extra dispatch")
            return dict(case=spec["case"], model=session["model"], decisions=i+1, attachments=3*(i+1),
                        chunks=i, rows=len(rows), physics_steps=state["physics_step"], success=state["success"],
                        stop=reason)
        call = read(f"request-{i}.json")
        reply = read(f"reply-{i}.json")
        frame = f"frame-{i}.npz"
        if (final or step["instruction"] != call["prompt"] or call["prompt"] != reply["prompt"]
                or Path(call["frame"]).name != frame or reply["frame"] != frame
                or reply["seed"] != call["seed"] or call["seed"] != 42+i):
            raise ValueError("unmatched policy input")
        record = read(f"frame-{i+1}.json")
        after = record["env"]
        trace(rows[state["steps"]:after["steps"]], state, after, reply)
        previous = dict(instruction=step["instruction"], token_sha256=reply["token_sha256"],
                        executed_rows=after["steps"] - state["steps"],
                        physics_steps=after["physics_step"] - state["physics_step"])
    raise ValueError("missing terminal decision")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--objects", type=Path, required=True)
    parser.add_argument("--chunks", type=int, required=True)
    opts = parser.parse_args()
    print(json.dumps(audit(opts.run, opts.objects, opts.chunks)))

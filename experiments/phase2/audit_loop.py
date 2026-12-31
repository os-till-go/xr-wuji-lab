"""Read-only audit of XR decisions, native actions and a recorded outcome."""
import argparse
import json
from pathlib import Path

import cases
from experiments.phase2.brain import content, decision, verify_feedback, verify_turn
from experiments.phase2.pi05_policy import verified_actions


def trace(rows, before, after, reply, *, start=0, count=32):
    actions = verified_actions(reply)
    if (type(start) is not int or type(count) is not int or start < 0 or not 1 <= count <= len(actions) - start
            or not rows or len(rows) > count or len(rows) != after["steps"] - before["steps"]
            or (len(rows) != count and not after["done"])):
        raise ValueError("unexpected dispatch count")
    state = before
    for action, row in zip(actions[start:start + count].tolist(), rows):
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


def budget_error(events, model):
    start, = [e["data"] for e in events if e["type"] == "turn/start"]
    end, = [e["data"] for e in events if e["type"] == "turn/end"]
    if end["turn"] != start["turn"] or end["reason"]["kind"] != "error":
        raise ValueError("expected a failed decision")
    status, _, body = end["reason"]["error"]["message"].partition(":")
    if status != "422" or json.loads(body).get("type") != "budget_exceeded":
        raise ValueError("expected provider budget error")
    if any(e["type"] in ("tool/call", "assistant/message", "permission/preset") for e in events):
        raise ValueError("unexpected activity during refused decision")
    if any(e["data"]["model"] != model for e in events if e["type"] == "request/context"):
        raise ValueError("unexpected Brain model")


def audit(folder, objects, budget, *, interrupted=False):
    def read(name):
        return json.loads((folder / name).read_text())

    session = read("session.json")
    record = read("frame-0.json")
    spec = cases.select(record["case"])
    cases.verify_start(spec, record["env"])
    rows = [json.loads(s) for s in (folder / "actions.jsonl").read_text().splitlines()]
    previous = None
    requests = set()
    last_input = len(list(folder.glob("input-*.json"))) - 1
    for i in range(budget + 1):
        state = record["env"]
        final = i == budget or state["done"]
        request = read(f"input-{i}.json")
        if (request["sessionId"] != session["session"] or request["requestId"] in requests
                or read(f"accepted-{i}.json").get("accepted") is not True
                or request["content"] != content(spec, folder, i, previous, final)):
            raise ValueError("unmatched or duplicate Brain input")
        requests.add(request["requestId"])
        events = read(f"events-{i}.json")
        if interrupted and i == last_input:
            budget_error(events, session["model"])
            verify_feedback(events, request["content"], objects)
            if state["done"] or len(rows) != state["steps"] or (folder / "terminal.json").exists():
                raise ValueError("motion after the last verified frame or conflicting outcome")
            for prefix, count in (("decision", i), ("request", i), ("reply", i),
                                  ("input", i + 1), ("accepted", i + 1), ("events", i + 1)):
                expected = {f"{prefix}-{j}.json" for j in range(count)}
                if {p.name for p in folder.glob(f"{prefix}-*.json")} != expected:
                    raise ValueError("inconsistent interrupted dispatch history")
            return dict(case=spec["case"], model=session["model"], decisions=i, accepted=i + 1,
                        attachments=3 * (i + 1), rows=len(rows), physics_steps=state["physics_step"],
                        last_success=state["success"], outcome="interrupted", cause="budget_exceeded")
        text = verify_turn(events, request["content"], session["model"], objects)
        step = decision(text, i)
        if step != read(f"decision-{i}.json"):
            raise ValueError("decision changed")
        if step["op"] == "stop":
            if interrupted:
                raise ValueError("decision to stop before the expected budget error")
            terminal = read("terminal.json")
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
    parser.add_argument("--budget-interruption", action="store_true", help="audit a final 422 budget refusal")
    opts = parser.parse_args()
    print(json.dumps(audit(opts.run, opts.objects, opts.chunks, interrupted=opts.budget_interruption)))

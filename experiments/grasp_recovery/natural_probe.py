"""Collect the development prefix through the first natural B01 recovery opportunity."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

import cases
from experiments.grasp_recovery import contact_audit, history, monitor, restaging as skill, restaging_probe as local
from experiments.phase2 import audit_loop, pi05_policy as policy
from experiments.phase2 import finish_recovery as finish, paired_replay as pairs
from experiments.phase2 import recovery, robotwin_probe as probe
from experiments.phase2.paired_replay import read


FORK = 21
ANCHOR = 12


@contextmanager
def trail_recorder(worker, folder, observer):
    previous = worker.observation
    last = -1
    with (folder / "observed-trail.jsonl").open("x") as log:
        def observed():
            nonlocal last
            obs = previous()
            row = worker.env_state()["steps"]
            if row == last + 1:
                point = dict(row=row, measured={side: worker.state(side)["arm"] for side in probe.SIDES})
                print(json.dumps(point, allow_nan=False), file=log, flush=True)
                last = row
                if observer is not None and row % 32 == 0:
                    stamp = time.time_ns()
                    images = {role: obs["observation"][name]["rgb"] for name, role in probe.CAMERAS.items()}
                    commands = {side: float(obs["joint_action"][side + "_gripper"]) for side in probe.SIDES}
                    decision = observer.observe(row=row, images=images, commands=commands, measured=point["measured"],
                                                captured_ns=stamp, now_ns=time.time_ns(), receipt="complete",
                                                block_end=True)
                    with (folder / "monitor.jsonl").open("a") as events:
                        print(json.dumps(dict(row=row, **decision), allow_nan=False), file=events)
            elif row != last:
                raise ValueError("gap in observed native trajectory")
            return obs
        worker.observation = observed
        try:
            yield
        finally:
            worker.observation = previous


def restore(worker, args, branch, stopped, observer):
    with trail_recorder(worker, args.out, observer):
        finish.restore(worker, args.source, args.out, branch, stopped, "recover")
        with (args.out / "extended.jsonl").open("x") as journal:
            for i in range(finish.FORK, FORK):
                reply = read(args.continued / f"reply-{i}.json")
                actions = pairs.checked_actions(reply, i, recovery.PROMPTS["recover"])
                probe.execute_chunk(worker, actions, 32, stopped, journal, measure_left=True)
                if stopped():
                    raise InterruptedError("stopped in first naturally eligible prefix")
                frame = probe.capture(worker, finish.SPEC, args.out, i + 1)
                pairs.verify_frame(read(args.continued / f"frame-{i+1}.json"), frame)
    rows = (args.out / "extended.jsonl").read_text().splitlines()
    expected = (args.continued / "actions.jsonl").read_text().splitlines()[:len(rows)]
    if (len(rows) != 32 * (FORK - finish.FORK) or list(map(json.loads, expected)) != list(map(json.loads, rows))
            or len((args.out / "observed-trail.jsonl").read_text().splitlines()) != 32 * FORK + 1):
        raise ValueError("changed native replay")
    return frame


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def trial(worker, args, branch, frame, observer, stopped, deadline):
    out = args.out
    ex = local.ReplayedExecutor(worker, out, branch, args.continued, stopped, fork=FORK)
    trail = {t["row"]: t["measured"] for t in lines(out / "observed-trail.jsonl")}
    ex.trail = trail
    candidates = [d for d in lines(out / "monitor.jsonl") if d["eligible"]]
    if len(candidates) != 1 or candidates[0]["row"] != FORK*32:
        raise ValueError("first unforced permit did not occur at the expected boundary")
    decision, = candidates
    anchor = read(out / f"frame-{ANCHOR}.json")
    if (decision["side"], decision["target"], decision["anchor_row"]) != ("left", "blue", anchor["env"]["steps"]):
        raise ValueError("wrong target or historical open pose in monitor permit")
    with (out / "skill.jsonl").open("x") as stream, contact_audit.record(worker, out, side=decision["side"]):
        receipt = ex.restage(frame, side=decision["side"], staging=anchor, target=decision["target"], journal=stream)
    post = probe.capture(worker, finish.SPEC, out, FORK + 1)
    command = np.asarray(lines(out / "skill.jsonl")[-1]["action"])[[6, 13]]
    obs = history.common_inputs(out / f"frame-{FORK+1}.npz", post, row=receipt["end_row"], receipt="complete",
                                commands=dict(zip(probe.SIDES, np.clip(command, 0, 1).tolist())))
    obs["now_ns"] = time.time_ns()
    post_decision = observer.observe(**obs)
    with (out / "monitor.jsonl").open("a") as events:
        print(json.dumps(dict(row=receipt["end_row"], **post_decision), allow_nan=False), file=events)
    ex.handback(post, target_visible=observer.visible(obs["images"], decision["target"]))
    stale, fresh = local.predictions(out, args.checkpoint, deadline, fork=FORK)
    with (out / "fresh-actions.jsonl").open("x") as stream:
        before = worker.env_state()
        try:
            ex.policy(post, fresh["frame"], stale, 32, stream)
        except ValueError as err:
            if "stale policy reply" not in str(err) or worker.env_state() != before or stream.tell():
                raise
            probe.write_json(out / "rejected.json", dict(row=before["steps"], physics=before["physics_step"],
                                                       frame=stale["frame"], error=str(err)))
        else:
            raise RuntimeError("stale prediction was dispatched")
        ex.policy(post, fresh["frame"], fresh, 32, stream)
    end = probe.capture(worker, finish.SPEC, out, FORK + 2)
    probe.write_json(out / "STOP", dict(cause="development_probe_limit", row=end["env"]["steps"]))
    probe.write_json(out / "terminal.json", dict(policy_exited=True, state=end["env"]))


def audit(out, branch, continued):
    finish.verify_replay(out, branch)
    extended = lines(out / "extended.jsonl")
    if len(extended) != 32 or extended != lines(continued / "actions.jsonl")[:32]:
        raise ValueError("incorrect pre-intervention extension")
    pre, post, end = (read(out / f"frame-{i}.json") for i in (FORK, FORK+1, FORK+2))
    pairs.verify_frame(read(continued / f"frame-{FORK}.json"), pre)
    trail = {t["row"]: t["measured"] for t in lines(out / "observed-trail.jsonl")}
    if list(trail) != list(range(FORK*32+1)):
        raise ValueError("incomplete witnessed trajectory")
    for i in range(FORK+1):
        if trail[i*32] != read(out / f"frame-{i}.json")["measured"]:
            raise ValueError("historical measurement differs from independent observation")
    decisions = lines(out / "monitor.jsonl")
    history_events = decisions[:-1]
    permits = [d for d in history_events if d["eligible"]]
    if ([d["row"] for d in history_events] != list(range(0, FORK*32+1, 32)) or len(permits) != 1
            or (permits[0]["row"], permits[0]["anchor_row"], permits[0]["side"], permits[0]["target"]) !=
            (FORK*32, ANCHOR*32, "left", "blue")):
        raise ValueError("natural monitor permit mismatch")
    anchor = read(out / f"frame-{ANCHOR}.json")
    actions, count, selected = skill.plan(pre, "left", anchor, trail)
    moves = lines(out / "skill.jsonl")
    audit_loop.trace(moves, pre["env"], post["env"],
                     dict(actions=actions.tolist(), action_sha256=probe.digest(actions)), count=count)
    events = lines(out / "executor.jsonl")
    expected_events = ["acquired", "verified_development_prefix", "intent", "receipt", "handback", "intent", "receipt"]
    if ([e["event"] for e in events] != expected_events or events[2]["historical_rows"] != selected
            or selected is None or not events[4]["target_visible"] or events[4]["observation"] != skill.fingerprint(post)
            or post["measured"]["left"] != moves[-1]["skill_measured"] or decisions[-1]["row"] != post["env"]["steps"]
            or events[5]["input_file"] != f"frame-{FORK+1}.npz"):
        raise ValueError("restaging or handback evidence mismatch")
    for name, idx in (("stale", FORK), ("fresh", FORK+1)):
        request, reply = (read(out / f"{key}-{name}.json") for key in ("request", "reply"))
        file = out / f"frame-{idx}.npz"
        inputs = policy.observation(file, finish.PROMPT)
        if (reply["input_id"] != policy.observation_id(file, inputs) or reply["prompt"] != finish.PROMPT
                or request["seed"] != reply["seed"] or reply["seed"] != 42 + FORK
                or request["prompt"] != finish.PROMPT or Path(request["frame"]).name != file.name
                or reply["frame"] != file.name):
            raise ValueError("policy input mismatch")
        policy.verified_actions(reply)
    stale, fresh = (read(out / f"reply-{name}.json") for name in ("stale", "fresh"))
    audit_loop.trace(lines(out / "fresh-actions.jsonl"), post["env"], end["env"], fresh)
    rejected = read(out / "rejected.json")
    if (stale["action_sha256"] == fresh["action_sha256"] or rejected["row"] != post["env"]["steps"]
            or rejected["physics"] != post["env"]["physics_step"] or rejected["frame"] != stale["frame"]
            or read(out / "terminal.json") != dict(policy_exited=True, state=end["env"])
            or read(out / "STOP") != dict(cause="development_probe_limit", row=end["env"]["steps"])):
        raise ValueError("stale control, fresh prediction or termination mismatch")
    physics = contact_audit.audit(out, side="left")
    return dict(development_only=True, permit_row=permits[0]["row"], anchor=permits[0]["anchor_row"],
                rows=selected, handback=events[4], skill_rows=count, skill_physics=physics["physics_steps"],
                physical_audit=physics, passed=physics["passed"], rejected_rows=0,
                fresh_rows=len(lines(out / "fresh-actions.jsonl")), end_row=end["env"]["steps"],
                fresh_action_sha256=fresh["action_sha256"], stale_action_sha256=stale["action_sha256"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("source", "objects", "previous", "continued", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--collect-only", action="store_true")
    mode.add_argument("--sim-write", action="store_true")
    p.add_argument("--checkpoint", type=Path)
    args = p.parse_args()
    for k in ("source", "objects", "previous", "continued", "out"):
        setattr(args, k, getattr(args, k).resolve())
    branch = finish.verify_source(args.source, args.objects, args.previous, "recover")
    if not args.sim_write and not args.collect_only:
        result = audit(args.out, branch, args.continued)
        if read(args.out / "result.json") != result:
            raise ValueError("saved natural skill report differs from audit")
        print(json.dumps(result, allow_nan=False))
        return
    if args.sim_write:
        if not args.checkpoint:
            p.error("--sim-write requires --checkpoint")
        args.checkpoint = args.checkpoint.resolve(strict=True)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env
    os.chdir(root)
    worker = Env(str(root), finish.SPEC["task"], finish.SPEC["config"], finish.SPEC["seed"], "cuda:0")
    deadline = time.monotonic() + 1200
    try:
        def stopped():
            return (args.out/"STOP").exists() or time.monotonic() >= deadline
        observer = None if args.collect_only else monitor.Monitor(finish.SPEC["task"])
        frame = restore(worker, args, branch, stopped, observer)
        if args.collect_only:
            probe.write_json(args.out / "STOP", dict(cause="observed_prefix_only", row=frame["env"]["steps"]))
        else:
            trial(worker, args, branch, frame, observer, stopped, deadline)
    finally:
        worker.close()
    if args.sim_write:
        report = audit(args.out, branch, args.continued)
        probe.write_json(args.out / "result.json", report)
        print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()

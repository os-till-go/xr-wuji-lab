"""Exercise one locally bounded handback on the historical B01 recover branch."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

import cases
from experiments.grasp_recovery import restaging as skill
from experiments.grasp_recovery.vision import visible as monitor_visible
from experiments.phase2 import audit_loop, finish_recovery as finish, paired_replay as pairs
from experiments.phase2 import pi05_policy as policy, recovery, robotwin_probe as probe
from experiments.phase2.paired_replay import read


FORK = 22  # row 704 of the old recover-language branch
ANCHOR = 12
SIDE, TARGET = "left", "blue"


def blue_evidence(path):
    """Measure the named blue block on this development scene using only RGB."""
    images = policy.observation(path, finish.PROMPT)["images"]
    result = {}
    for camera in ("cam_high", "cam_left_wrist"):
        red, green, blue = images[camera].astype(int)
        rows, cols = np.nonzero((blue > 70) & (10 * blue > 17 * red) & (20 * blue > 27 * green))
        result[camera] = dict(pixels=len(cols), xy=[float(cols.mean()), float(rows.mean())] if len(cols) else None)
    return result


def shared_visibility(path):
    arrays = policy.observation(path, finish.PROMPT)["images"]
    return monitor_visible({role: arrays[key].transpose(1, 2, 0) for key, role in policy.CAMERAS.items()}, TARGET)


def visible(stats):
    return stats["cam_high"]["pixels"] >= 80


def exercise_inputs(folder):
    """A predetermined empty-hand engineering fixture independent of the monitor's eligibility."""
    evidence = {str(i * 32): blue_evidence(folder / f"frame-{i}.npz") for i in (ANCHOR, 20, 21, FORK)}
    poses = [read(folder / f"frame-{i}.json") for i in (20, 21, FORK)]
    views = [evidence[str(i * 32)] for i in (20, 21, FORK)]
    if not all(map(visible, evidence.values())):
        raise ValueError("missing blue block from head camera")
    reference = np.asarray(views[0]["cam_high"]["xy"])
    delta = [float(np.linalg.norm(np.asarray(v["cam_high"]["xy"]) - reference)) for v in views[1:]]
    xyz = [np.asarray(f["measured"][SIDE]["end_pose"][:3]) for f in poses]
    departures = [float(np.linalg.norm(b - a)) for a, b in zip(xyz[:-1], xyz[1:])]
    if (max(delta) > 5 or min(departures) < 0.2 or any(v["cam_left_wrist"]["pixels"] >= 20 for v in views[1:])
            or any(f["measured"][SIDE]["gripper"] > 0.04 or f["native"][6] > 0.16 for f in poses)):
        raise ValueError("historical fixture lacks separate block, hand motion, or repeated closed-empty readings")
    return dict(views=evidence, head_center_displacements_px=delta, tcp_displacements_m=departures,
                measured_openings=[f["measured"][SIDE]["gripper"] for f in poses])


class ReplayedExecutor(skill.Executor):
    """Development-only bridge from a physically replayed and audited historical prefix."""

    def __init__(self, worker, out, branch, continued, stopped, *, fork=FORK):
        super().__init__(worker, out, finish.PROMPT, stopped)
        if self.state != "unverified_prefix":
            raise ValueError("expected the historical fork")
        finish.verify_replay(out, branch)
        frames = [read(out / f"frame-{i}.json") for i in range(fork + 1)]
        rows = [json.loads(line) for line in (out / "extended.jsonl").read_text().splitlines()]
        for i in range(finish.FORK, fork):
            pairs.verify_frame(read(continued / f"frame-{i+1}.json"), frames[i+1])
            reply = read(continued / f"reply-{i}.json")
            pairs.checked_actions(reply, i, recovery.PROMPTS["recover"])
            pos = 32 * (i - finish.FORK)
            audit_loop.trace(rows[pos:pos + 32], frames[i]["env"], frames[i+1]["env"], reply)
        if (len(rows) != 32 * (fork - finish.FORK)
                or skill.boundary(rows[-1]["env"]) != self._current or
                skill.boundary(frames[-1]["env"]) != self._current):
            raise ValueError("live boundary does not match completed dispatch")
        self._observed = {f["env"]["steps"]: skill.fingerprint(f) for f in frames[:-1]}
        self._last_op = "policy"
        self._seed = 42 + fork
        self.state = "policy"
        self._event("verified_development_prefix", row=frames[-1]["env"]["steps"], previous_prompt="recover",
                    physics=frames[-1]["env"]["physics_step"])


def predictions(folder, checkpoint, deadline, *, fork=FORK):
    requests = [dict(frame=str(folder / f"frame-{i}.npz"), prompt=finish.PROMPT, seed=42 + fork)
                for i in (fork, fork + 1)]
    cmd = [os.environ["OPENPI_PYTHON"], "-m", "experiments.phase2.pi05_policy",
           "--pipe", "--checkpoint", str(checkpoint), "--device", "cpu"]
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", PYTHONPATH=os.environ["OPENPI_OVERLAY"])
    inputs = "".join(json.dumps(request) + "\n" for request in requests)
    for name, request in zip(("stale", "fresh"), requests):
        probe.write_json(folder / f"request-{name}.json", request)
    result = subprocess.run(cmd, input=inputs, text=True, stdout=subprocess.PIPE, check=True, env=env,
                            cwd=Path(cases.__file__).resolve().parent, timeout=max(1., deadline - time.monotonic()))
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    if len(replies) != len(requests):
        raise ValueError("missing prediction or unexpected reply")
    for name, request, reply in zip(("stale", "fresh"), requests, replies):
        if ((reply["frame"], reply["seed"], reply["prompt"], reply["device"])
                != (Path(request["frame"]).name, request["seed"], finish.PROMPT, "cpu")):
            raise ValueError("prediction does not match fresh or stale control request")
        policy.verified_actions(reply)
        probe.write_json(folder / f"reply-{name}.json", reply)
    return replies


def run(args, branch):
    out = args.out
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env
    os.chdir(root)
    worker = Env(str(root), finish.SPEC["task"], finish.SPEC["config"], finish.SPEC["seed"], "cuda:0")
    deadline = time.monotonic() + 1200

    def stopped():
        return (out / "STOP").exists() or time.monotonic() >= deadline

    try:
        finish.restore(worker, args.source, out, branch, stopped, "recover")
        with (out / "extended.jsonl").open("x") as journal:
            for i in range(finish.FORK, FORK):
                reply = read(args.continued / f"reply-{i}.json")
                actions = pairs.checked_actions(reply, i, recovery.PROMPTS["recover"])
                probe.execute_chunk(worker, actions, 32, stopped, journal, measure_left=True)
                if stopped():
                    raise InterruptedError("stopped during historical extension")
                frame = probe.capture(worker, finish.SPEC, out, i + 1)
                pairs.verify_frame(read(args.continued / f"frame-{i+1}.json"), frame)
        ex = ReplayedExecutor(worker, out, branch, args.continued, stopped)
        probe.write_json(out / "visual-evidence.json", exercise_inputs(out))
        with (out / "skill.jsonl").open("x") as journal:
            ex.restage(frame, side=SIDE, target=TARGET, staging=read(out / f"frame-{ANCHOR}.json"), journal=journal)
        post = probe.capture(worker, finish.SPEC, out, FORK + 1)
        handback_visible = shared_visibility(out / f"frame-{FORK+1}.npz")
        ex.handback(post, target_visible=handback_visible)
        stale, fresh = predictions(out, args.checkpoint, deadline)
        with (out / "fresh-actions.jsonl").open("x") as journal:
            before = worker.env_state()
            try:
                ex.policy(post, fresh["frame"], stale, 32, journal)
            except ValueError as err:
                if "stale policy reply" not in str(err) or worker.env_state() != before or journal.tell() != 0:
                    raise
                probe.write_json(out / "rejected.json", dict(row=before["steps"], physics=before["physics_step"],
                                                           frame=stale["frame"], error=str(err)))
            else:
                raise RuntimeError("stale policy was accepted")
            ex.policy(post, fresh["frame"], fresh, 32, journal)
        end = probe.capture(worker, finish.SPEC, out, FORK + 2)
        probe.write_json(out / "STOP", dict(cause="development_probe_limit", state=end["env"]))
        probe.write_json(out / "terminal.json", dict(policy_exited=True, state=end["env"]))
    finally:
        worker.close()


def audit(out, branch, continued):
    finish.verify_replay(out, branch)
    last = read(out / f"frame-{finish.FORK}.json")
    extended = [json.loads(line) for line in (out / "extended.jsonl").read_text().splitlines()]
    expected = [json.loads(line) for line in (continued / "actions.jsonl").read_text().splitlines()[:len(extended)]]
    if len(extended) != (FORK - finish.FORK) * 32 or extended != expected:
        raise ValueError("changed historical extension")
    for i in range(finish.FORK + 1, FORK + 1):
        last = read(out / f"frame-{i}.json")
        pairs.verify_frame(read(continued / f"frame-{i}.json"), last)
    anchor = read(out / f"frame-{ANCHOR}.json")
    post = read(out / f"frame-{FORK+1}.json")
    end = read(out / f"frame-{FORK+2}.json")
    moves = [json.loads(line) for line in (out / "skill.jsonl").read_text().splitlines()]
    fresh_rows = [json.loads(line) for line in (out / "fresh-actions.jsonl").read_text().splitlines()]
    actions = skill.skill_actions(last, SIDE, anchor)[:skill.SKILL_ROWS]
    if len(moves) != skill.SKILL_ROWS or not np.array_equal(actions, [r["action"] for r in moves]):
        raise ValueError("skill commands differ from frozen local trajectory")
    row, physics = last["env"]["steps"], last["env"]["physics_step"]
    for move in moves:
        row += 1
        if (move["env"]["steps"] != row or move["env"]["done"]
                or move["checks"] != [[s, False] for s in range(physics + 1, move["env"]["physics_step"] + 1)]):
            raise ValueError("discontinuous skill judge trace")
        physics = move["env"]["physics_step"]
    if (post["env"]["steps"], post["env"]["physics_step"], post["measured"][SIDE]) != (
            row, physics, moves[-1]["skill_measured"]):
        raise ValueError("skill endpoint mismatch")
    stale, fresh = (read(out / f"reply-{name}.json") for name in ("stale", "fresh"))
    for name, reply, idx in (("stale", stale, FORK), ("fresh", fresh, FORK+1)):
        request = read(out / f"request-{name}.json")
        policy.verified_actions(reply)
        if (Path(request["frame"]).name != reply["frame"] or reply["frame"] != f"frame-{idx}.npz"
                or request["seed"] != 42+FORK or reply["seed"] != request["seed"]
                or reply["prompt"] != request["prompt"] or reply["prompt"] != finish.PROMPT):
            raise ValueError("prediction provenance mismatch")
    if stale["images"] == fresh["images"] or stale["action_sha256"] == fresh["action_sha256"]:
        raise ValueError("refresh did not produce a new prediction")
    audit_loop.trace(fresh_rows, post["env"], end["env"], fresh)
    evidence = exercise_inputs(out)
    events = [json.loads(line) for line in (out / "executor.jsonl").read_text().splitlines()]
    handback = events[4]
    q, xyz, opening = skill.arm(post, SIDE)
    goal, ref_xyz, _ = skill.arm(anchor, SIDE)
    if ([e["event"] for e in events] != ["acquired", "verified_development_prefix", "intent", "receipt",
                                         "handback", "intent", "receipt"]
            or events[2]["anchor_row"] != ANCHOR * 32 or events[3]["rows"] != skill.SKILL_ROWS
            or handback["opening"] != opening or handback["tcp_error_m"] != float(np.linalg.norm(xyz - ref_xyz))
            or handback["max_joint_error_rad"] != float(np.max(abs(q - goal))) or not handback["target_visible"]
            or handback["row"] != post["env"]["steps"] or not shared_visibility(out / f"frame-{FORK+1}.npz")
            or evidence != read(out / "visual-evidence.json")
            or read(out / "rejected.json")["row"] != row or read(out / "rejected.json")["physics"] != physics
            or read(out / "STOP") != dict(cause="development_probe_limit", state=end["env"])
            or read(out / "terminal.json") != dict(policy_exited=True, state=end["env"])):
        raise ValueError("skill handback or stop evidence mismatch")
    return dict(development_only=True, original_task_trial=False, prefix_rows=last["env"]["steps"],
                anchor_row=ANCHOR * 32, skill_rows=len(moves), skill_physics=physics - last["env"]["physics_step"],
                handback=handback, fresh_rows=len(fresh_rows), rejected_rows=0, final_row=end["env"]["steps"],
                final_physics=end["env"]["physics_step"], native_done=end["env"]["done"],
                visual_evidence=evidence, fresh_action_sha256=fresh["action_sha256"],
                pre_skill_action_sha256=stale["action_sha256"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "objects", "previous", "continued", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--checkpoint", type=Path)
    p.add_argument("--sim-write", action="store_true")
    args = p.parse_args()
    for name in ("source", "objects", "previous", "continued", "out"):
        setattr(args, name, getattr(args, name).resolve())
    branch = finish.verify_source(args.source, args.objects, args.previous, "recover")
    if args.sim_write:
        if not args.checkpoint:
            p.error("--sim-write requires --checkpoint")
        args.checkpoint = args.checkpoint.resolve(strict=True)
        run(args, branch)
    report = audit(args.out, branch, args.continued)
    if args.sim_write:
        probe.write_json(args.out / "result.json", report)
    elif read(args.out / "result.json") != report:
        raise ValueError("saved result differs from independent audit")
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()

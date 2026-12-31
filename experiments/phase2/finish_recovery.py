"""Finish a B01 recovery branch in a new simulation from an audited prefix."""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sys
import time

import cases
from experiments.phase2 import audit_loop, paired_replay as pairs, pi05_policy as policy, recovery, robotwin_probe as probe
from experiments.phase2.paired_replay import read

FORK = recovery.FORK + recovery.CHUNKS
SPEC = cases.select("B01")
PROMPT = SPEC["instruction"]
BUDGET = (SPEC["step_limit"] + 31) // 32 - FORK


def placement_prompt(success, objects):
    """Use one previously recorded instruction without exposing simulator coordinates."""
    result = audit_loop.audit(success, objects, 38)
    if (result["case"] != "B01" or not result["success"] or result["rows"] != 460
            or result["chunks"] != 15 or result["stop"] != "done"):
        raise ValueError("expected the previously verified B01 success")
    prompt = read(success / "decision-14.json")["instruction"]
    if not prompt.strip() or prompt == PROMPT:
        raise ValueError("missing alternative placement instruction")
    return prompt


def verify_source(source, objects, previous, mode="task"):
    recovery.validate_source(source, objects)
    branch = previous / mode
    report = recovery.audit(branch, source, mode, previous / "controls")
    fork = read(branch / f"frame-{FORK}.json")
    if (report != read(branch / "recovery.json") or report["reason"] != "probe_limit"
            or fork["env"]["steps"] != FORK * 32 or fork["env"]["step_limit"] != SPEC["step_limit"]
            or fork["env"]["instruction"] != PROMPT or fork["env"]["success"]):
        raise ValueError("expected a complete nonterminal recovery checkpoint")
    return branch


def verify_replay(folder, branch):
    for new, old in (("prefix.jsonl", "prefix.jsonl"), ("replayed.jsonl", "actions.jsonl")):
        with (folder / new).open() as actual, (branch / old).open() as expected:
            for line in expected:
                if json.loads(actual.readline()) != json.loads(line):
                    raise ValueError("replay action, gripper, plan or judge drift")
            if actual.read():
                raise ValueError("extra replay actions")
    for index in range(FORK + 1):
        name = f"frame-{index}.json"
        frame = read(folder / name)
        pairs.verify_frame(read(branch / name), frame)
        policy.observation(folder / f"frame-{index}.npz", PROMPT)
    return frame


def restore(worker, source, folder, branch, stopped, mode="task"):
    recovery.restore_miss(worker, source, folder, stopped)
    with (folder / "replayed.jsonl").open("x") as journal:
        for index in range(recovery.FORK, FORK):
            reply = read(branch / f"reply-{index}.json")
            actions = pairs.checked_actions(reply, index, recovery.PROMPTS[mode])
            probe.execute_chunk(worker, actions, 32, stopped, journal, measure_left=True)
            if stopped():
                raise InterruptedError("stopped in checkpoint replay")
            frame = probe.capture(worker, SPEC, folder, index + 1)
            pairs.verify_frame(read(branch / f"frame-{index + 1}.json"), frame)
    return verify_replay(folder, branch)


@contextmanager
def record_placement(worker, folder):
    """Read blue-block contacts and positions at the native judge, without stepping past success."""
    env = worker.env
    judge = env.check_success
    blue = env.block3.actor
    with (folder / "placement.jsonl").open("x") as log:
        def observed():
            ok = judge()
            touching = []
            table_impulse = 0.0
            for contact in env.scene.get_contacts():
                a, b = (body.entity for body in contact.bodies)
                if contact.points and blue in (a, b):
                    other = b if a == blue else a
                    if other == env.table:
                        touching.append("table")
                        table_impulse += sum(math.hypot(*point.impulse) for point in contact.points)
                    else:
                        touching.append(other.name)
            sample = dict(step=worker.steps, row=env.take_action_cnt, ok=bool(ok),
                          xyz=env.block3.get_pose().p.tolist(), contacts=sorted(touching), table_impulse=table_impulse,
                          command=[float(env.robot.get_left_gripper_val()), float(env.robot.get_right_gripper_val())])
            log.write(json.dumps(sample, allow_nan=False) + "\n")
            return ok

        env.check_success = observed
        try:
            yield log
        finally:
            env.check_success = judge


def placement(folder, chunks):
    """Link each sample to a physical step and to the independent boundary observations."""
    samples = []
    with (folder / "placement.jsonl").open() as log, (folder / "actions.jsonl").open() as actions:
        for line in actions:
            action = json.loads(line)
            for step, ok in action["checks"]:
                sample = json.loads(log.readline())
                if ((sample["step"], sample["row"], sample["ok"]) != (step, action["env"]["steps"], ok)
                        or len(sample["xyz"]) != 3 or not all(map(math.isfinite, sample["xyz"]))
                        or len(sample["command"]) != 2 or any(not 0 <= x <= 1 for x in sample["command"])
                        or not isinstance(sample["contacts"], list) or not math.isfinite(sample["table_impulse"])
                        or sample["table_impulse"] < 0 or sample["table_impulse"] > 0 and "table" not in sample["contacts"]):
                    raise ValueError("placement sample does not match judge")
                samples.append(sample)
        if log.read():
            raise ValueError("extra physics samples")
    first = samples[0]["step"]
    for index, chunk in enumerate(chunks, FORK + 1):
        sample = samples[chunk["physics"] - first]
        frame = read(folder / f"frame-{index}.json")
        if (sample["xyz"] != frame["objects_xyz_wxyz"]["block3"][:3]
                or sample["command"] != [frame["native"][6], frame["native"][13]]):
            raise ValueError("placement differs from observed boundary")
    tail = []
    for sample in reversed(samples):
        if "table" not in sample["contacts"]:
            break
        tail.append(sample)
    released = 0
    for sample in tail:
        if set(sample["contacts"]) != {"table"}:
            break
        released += 1
    return dict(physics_steps=len(samples), first_table_step=next(
        (s["step"] for s in samples if "table" in s["contacts"]), None),
        final_table_steps=len(tail), final_table_only_steps=released, final_contacts=samples[-1]["contacts"],
        final_table_impulse=samples[-1]["table_impulse"],
        max_drift_from_end_mm=max((1000 * math.dist(s["xyz"], samples[-1]["xyz"]) for s in tail), default=None),
        last_25_steps_drift_mm=max(1000 * math.dist(s["xyz"], samples[-1]["xyz"]) for s in samples[-25:]),
        final_command=samples[-1]["command"], xyz_mm={k: [1000 * v for v in xyz[:3]]
                                                    for k, xyz in frame["objects_xyz_wxyz"].items()})


def audit(folder, branch, control, mode="task", *, alternative=None):
    fork = verify_replay(folder, branch)
    if alternative is None:
        report = recovery.audit_suffix(folder, fork, mode, FORK, BUDGET, control)
    else:
        if mode != "task":
            raise ValueError("placement contrast requires the task branch")
        report = recovery.audit_suffix(folder, fork, "place", FORK, 1, control, prompt=alternative)
    if alternative is None and report["reason"] != "done":
        raise ValueError("missing native terminal state")
    report["placement"] = placement(folder, report["chunks"])
    report["max_measured"] = max(chunk["max_measured"] for chunk in report["chunks"])
    report["rows_added"] = report["chunks"][-1]["row"] - FORK * 32
    report["elapsed_s"] = (read(folder / f"frame-{FORK + len(report['chunks'])}.json")["timestamp_ns"]
                           - read(folder / "frame-0.json")["timestamp_ns"]) / 1e9
    return report


def simulate(args, branch, control, alternative):
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env

    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    worker = Env(str(root), SPEC["task"], SPEC["config"], SPEC["seed"], "cuda:0")
    try:
        deadline = time.monotonic() + 1200

        def stopped():
            return (args.out / "STOP").exists() or time.monotonic() >= deadline

        fork = restore(worker, args.source, args.out, branch, stopped, args.mode)
        if stopped():
            raise InterruptedError("stopped before continuation")
        args.device, args.rows, args.chunks = "cpu", 32, 1 if alternative else BUDGET
        args.reset, args.fixed_prompt, args.brain_site = branch, None, None
        with record_placement(worker, args.out):
            probe.run_policy(worker, SPEC, args.out, args, fork, recovery=(FORK, alternative or recovery.PROMPTS[args.mode]),
                             deadline=deadline, control=control)
    finally:
        worker.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "objects", "previous", "control"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--mode", default="task", choices=recovery.PROMPTS)
    parser.add_argument("--placement-source", type=Path, help="use the successful B01 placement for one block only")
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--out", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sim-write", action="store_true")
    mode.add_argument("--predict-only", action="store_true", help="generate the independent frame 20 control on CPU")
    args = parser.parse_args()
    if args.placement_source and args.mode != "task":
        parser.error("--placement-source requires --mode task")
    args.source = args.source.resolve(strict=True)
    branch = verify_source(args.source, args.objects, args.previous.resolve(strict=True), args.mode)
    alternative = placement_prompt(args.placement_source, args.objects) if args.placement_source else None
    if args.sim_write or args.predict_only:
        if not args.checkpoint:
            parser.error("a checkpoint is required for prediction")
        args.checkpoint = args.checkpoint.resolve(strict=True)
    prompt = alternative or recovery.PROMPTS[args.mode]
    if args.predict_only:
        model = policy.load(args.checkpoint, "cpu")
        control = policy.infer(model, branch / f"frame-{FORK}.npz", prompt, 42 + FORK)
        probe.write_json(args.control, control)
        return
    if not args.out:
        parser.error("--out is required for simulation or audit")
    args.out = args.out.resolve()
    control = read(args.control)
    pairs.checked_actions(control, FORK, prompt)
    if control["device"] != "cpu" or not control["images"]:
        raise ValueError("invalid CPU control")
    if args.sim_write:
        simulate(args, branch, control, alternative)
    result = audit(args.out, branch, control, args.mode, alternative=alternative)
    if args.sim_write:
        probe.write_json(args.out / "finish.json", result)
    elif read(args.out / "finish.json") != result:
        raise ValueError("saved summary differs from audit")
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()

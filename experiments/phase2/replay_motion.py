"""Locate object motion inside a saved action block using only RoboTwin."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import cases
from experiments.phase2 import paired_replay as pairs, robotwin_probe as probe
from experiments.phase2.review_run import audit_fixed


def replay(worker, spec, source, out, block):
    deadline = time.monotonic() + 1200

    def stopped():
        return (out / "STOP").exists() or time.monotonic() >= deadline

    def verify(index):
        actual = probe.capture(worker, spec, out, index)
        pairs.verify_frame(pairs.read(source / f"frame-{index}.json"), actual)
        return actual["env"]["physics_step"]

    if worker.args["embodiment"] != ["aloha-agilex"]:
        raise ValueError("expected Aloha-AgileX")
    env = worker.env
    env.set_instruction(spec["instruction"])
    verify(0)
    judge = env.check_success
    first_step = pairs.read(source / f"frame-{block-1}.json")["env"]["physics_step"]
    samples = []

    def observe():
        success = judge()
        if worker.steps > first_step:
            positions = {name: getattr(env, name).get_pose().p.tolist()
                         for name in probe.OBJECTS[spec["case"]]}
            contacts = [[body.entity.name for body in contact.bodies]
                        for contact in env.scene.get_contacts() if contact.points]
            samples.append(dict(step=worker.steps, row=env.take_action_cnt, xyz_m=positions,
                                contacts=contacts))
        return success

    env.check_success = observe
    try:
        with (out / "actions.jsonl").open("x") as journal:
            for index in range(block):
                actions = pairs.read(source / f"reply-{index}.json")["actions"]
                probe.execute_chunk(worker, actions, 32, stopped, journal)
                if stopped():
                    raise InterruptedError("replay stopped")
                last_step = verify(index + 1)
    finally:
        env.check_success = judge
    if [s["step"] for s in samples] != list(range(first_step + 1, last_step + 1)):
        raise ValueError("missing physics samples")
    with (source / "actions.jsonl").open() as original, (out / "actions.jsonl").open() as actual:
        for row in actual:
            if json.loads(row) != json.loads(next(original)):
                raise ValueError("replay action, plan or judge drift")
    probe.write_json(out / "motion.json", samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--block", type=int, required=True, help="one-based action block")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sim-write", action="store_true")
    args = parser.parse_args()
    source = args.run.resolve(strict=True)
    summary = audit_fixed(source)
    if not 1 <= args.block <= summary["chunks"]:
        parser.error("block outside recorded execution")
    print(json.dumps(summary), flush=True)
    if not args.sim_write:
        return
    spec = cases.select(summary["case"])
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env

    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    worker = Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")
    try:
        replay(worker, spec, source, out, args.block)
    finally:
        worker.close()


if __name__ == "__main__":
    main()

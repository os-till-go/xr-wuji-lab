"""Replay a frozen switch and hold pair in isolated RoboTwin simulations."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

import cases
from experiments.phase2 import pi05_policy as policy
from experiments.phase2 import robotwin_probe as probe


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def checked_actions(reply, index, prompt):
    if (reply["prompt"], reply["seed"], reply["frame"]) != (prompt, 42 + index, f"frame-{index}.npz"):
        raise ValueError("wrong prompt, seed or input frame")
    values = policy.validate_actions(reply["actions"])
    # JSON preserves values but not the dtype used by OpenPI's digest.
    for dtype in (np.float64, np.float32):
        array = values.astype(dtype)
        if np.array_equal(array, values) and probe.digest(array) == reply["action_sha256"]:
            return values
    raise ValueError("action digest mismatch")


def load_pair(ref, source, comparison):
    case = ref["case"]
    first, second = policy.SUBGOALS[case]
    spec = cases.select(case)
    frames = [read(source / f"frame-{i}.json") for i in range(3)]
    probe.verify_reset(spec, ref, frames[0])
    for i, frame in enumerate(frames):
        env = frame["env"]
        if (frame["case"] != case or env["steps"] != 32 * i or env["done"]
                or env["task"] != spec["task"] or env["seed"] != spec["seed"]):
            raise ValueError("expected a complete nonterminal 64-row probe")
    terminal = read(source / "terminal.json")
    if terminal["state"] != frames[2]["env"] or terminal["policy_exited"] is not True:
        raise ValueError("source probe did not finish cleanly")

    blocks = {}
    for i, prompts in enumerate(((first,), (second, first, second))):
        live = read(source / f"reply-{i}.json")
        original = checked_actions(live, i, prompts[0])
        blocks["prefix" if i == 0 else "switch"] = original
        for j, prompt in enumerate(prompts):
            pred = read(comparison / f"prediction-{i}-{j}.json")
            actions = checked_actions(pred, i, prompt)
            if not live["images"] or pred["images"] != live["images"] or pred["device"] != live["device"]:
                raise ValueError("image or device mismatch")
            same_prompt = prompt == live["prompt"]
            same_tokens = pred["token_sha256"] == live["token_sha256"]
            if same_tokens != same_prompt or np.array_equal(actions, original) != same_prompt:
                raise ValueError("replay drift or missing instruction effect")
            if not same_prompt:
                blocks["hold"] = actions
    rows = (source / "actions.jsonl").read_text(encoding="utf8").splitlines()
    executed = [json.loads(line)["action"] for line in rows]
    if not np.array_equal(executed, np.vstack((blocks["prefix"], blocks["switch"]))):
        raise ValueError("source dispatch mismatch")
    return spec, frames, blocks


def verify_frame(expected, actual):
    for key in ("case", "native", "rgb", "objects_xyz_wxyz", "measured"):
        if expected[key] != actual[key]:
            raise ValueError(f"replay drift in {key}")
    for key in ("task", "seed", "steps", "physics_step", "done", "success"):
        if expected["env"][key] != actual["env"][key]:
            raise ValueError(f"replay drift in {key}")


def distances(frame):
    result = {}
    for name in probe.OBJECTS[frame["case"]]:
        xyz = np.asarray(frame["objects_xyz_wxyz"][name][:3])
        result[name] = {"z_mm": float(xyz[2] * 1000)}
        for side in probe.SIDES:
            tcp = frame["measured"][side]["end_pose"][:3]
            result[name][side + "_mm"] = float(np.linalg.norm(xyz - tcp) * 1000)
    return result


def report(mid, switch, hold):
    a, b, c = map(distances, (mid, switch, hold))
    delta = {name: {k: b[name][k] - c[name][k] for k in b[name]} for name in a}
    first, second = policy.SUBGOALS[mid["case"]]
    return dict(case=mid["case"], diagnostic_only=True, fork=a, switch=b, hold=c,
                prompts={"switch": [first, second], "hold": [first, first]},
                switch_minus_hold=delta, switch_env=switch["env"], hold_env=hold["env"])


def replay_pair(ref, spec, frames, blocks, out, make_worker):
    deadline = time.monotonic() + 1200

    def stopped():
        return (out / "STOP").exists() or time.monotonic() >= deadline

    def check_stop():
        if stopped():
            raise InterruptedError("pair stopped or timed out")

    ends = {}
    # Reproduce the original switch before testing the alternative.
    for branch in ("switch", "hold"):
        check_stop()
        folder = out / branch
        folder.mkdir(mode=0o700)
        worker = make_worker()
        try:
            if worker.args["embodiment"] != ["aloha-agilex"]:
                raise ValueError("expected Aloha-AgileX")
            worker.env.set_instruction(spec["instruction"])
            reset = probe.capture(worker, spec, folder, 0)
            probe.verify_reset(spec, ref, reset)
            verify_frame(frames[0], reset)
            with (folder / "actions.jsonl").open("x") as journal:
                for i, key in enumerate(("prefix", branch), 1):
                    check_stop()
                    probe.execute_chunk(worker, blocks[key], 32, stopped, journal)
                    check_stop()
                    frame = probe.capture(worker, spec, folder, i)
                    if i == 1 or branch == "switch":
                        verify_frame(frames[i], frame)
                    elif frame["env"]["steps"] != 64 and not frame["env"]["success"]:
                        raise ValueError("incomplete hold branch")
            ends[branch] = frame
        finally:
            worker.close()
    check_stop()
    return report(frames[1], ends["switch"], ends["hold"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--sim-write", action="store_true")
    args = parser.parse_args()
    ref = read(args.reference)
    spec, frames, blocks = load_pair(ref, args.probe, args.comparison)
    print("Verified paired inputs", spec["case"], flush=True)
    if not args.sim_write:
        return
    if not args.out:
        parser.error("--sim-write requires a fresh --out")
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env

    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"

    def make_worker():
        return Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")

    result = replay_pair(ref, spec, frames, blocks, out, make_worker)
    probe.write_json(out / "pair.json", result)
    print(json.dumps(result["switch_minus_hold"], allow_nan=False))


if __name__ == "__main__":
    main()

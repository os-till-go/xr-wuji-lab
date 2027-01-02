"""Isolated RoboTwin diagnostic with optional read-only Brain decisions. No hardware."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

import cases

CAMERAS = {"head_camera": "head", "left_camera": "left_wrist", "right_camera": "right_wrist"}
OBJECTS = {"B01": ("block1", "block2", "block3"), "C01": ("object1", "object2", "plasticbox")}
SIDES = ("left", "right")


def digest(array):
    header = f"{array.dtype}{array.shape}".encode("ascii")
    return hashlib.sha256(header + array.tobytes()).hexdigest()


def policy_frame(obs):
    """Match RoboTwin policy/pi05/deploy_policy.py and pi_model.py by camera name."""
    raw = obs["joint_action"]
    state = np.asarray(raw["vector"])
    ordered = [v for side in SIDES for v in [*raw[side + "_arm"], raw[side + "_gripper"]]]
    if (any(len(raw[side + "_arm"]) != 6 for side in SIDES)
            or state.shape != (14,) or not np.array_equal(state, ordered)
            or not np.isfinite(state).all() or np.any((state[[6, 13]] < 0) | (state[[6, 13]] > 1))):
        raise ValueError("unexpected native joint_action")
    frame = {"state": state.copy()}
    for name, role in CAMERAS.items():
        rgb = obs["observation"][name]["rgb"]
        if rgb.dtype != np.uint8 or rgb.shape != (240, 320, 3):
            raise ValueError(f"invalid camera {name}")
        frame["cam_" + ("high" if role == "head" else role)] = rgb.transpose(2, 0, 1).copy()
    return frame


def capture(worker, spec, folder, index, *, object_names=None):
    obs = worker.observation()
    stamp = time.time_ns()
    frame = policy_frame(obs)
    rgb = {role: digest(obs["observation"][name]["rgb"]) for name, role in CAMERAS.items()}
    arms = {side: worker.state(side)["arm"] for side in SIDES}
    objects = {}
    for name in OBJECTS[spec["case"]] if object_names is None else object_names:
        pose = getattr(worker.env, name).get_pose()
        objects[name] = np.concatenate([pose.p, pose.q]).tolist()
    record = dict(timestamp_ns=stamp, case=spec["case"], env=worker.env_state(),
                  measured=arms, native=frame["state"].tolist(), rgb=rgb, objects_xyz_wxyz=objects)
    np.savez(folder / f"frame-{index}.npz", **frame)
    write_json(folder / f"frame-{index}.json", record)
    return record


def verify_reset(spec, ref, record):
    cases.verify_start(spec, record["env"])
    if any(ref.get(k) != v for k, v in spec.items()) or ref["reset_camera_rgb_sha256"] != record["rgb"]:
        raise ValueError("case or reset camera mismatch")
    for side in SIDES:
        for key in ("joints_pos", "gripper", "end_pose"):
            if not np.array_equal(ref["arms"][side][key], record["measured"][side][key]):
                raise ValueError(f"measured reset mismatch for {side} {key}")


def write_json(path, data):
    with path.open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False, indent=2)


def execute_chunk(worker, actions, rows, stop, journal, *, measure_left=False, start=0):
    """Use the native qpos/TOPP path, with a stop boundary before every row."""
    from experiments.phase2.pi05_policy import validate_actions

    actions = validate_actions(actions)
    if (type(start) is not int or type(rows) is not int or start < 0
            or not 1 <= rows <= len(actions) - start):
        raise ValueError("invalid row count")
    env = worker.env
    scene = env.scene
    judge = env.check_success
    checks = []

    class CountedScene:
        def __getattr__(self, name):
            return getattr(scene, name)

        def step(self):
            scene.step()
            worker.steps += 1

    def checked():
        ok = judge()
        checks.append((worker.steps, bool(ok)))
        return ok

    env.scene = CountedScene()
    env.check_success = checked
    try:
        for row, action in enumerate(actions[start:start + rows]):
            before = worker.env_state()
            if stop() or before["done"]:
                break
            checks.clear()
            env.take_action(action, action_type="qpos")
            after = worker.env_state()
            record = dict(action=action.tolist(), env=after, checks=checks, plan=getattr(env, "last_plan", None))
            if measure_left:
                record["left_open"] = worker.state("left")["arm"]["gripper"]
            journal.write(json.dumps(record, allow_nan=False) + "\n")
            journal.flush()
            if (after["steps"] != before["steps"] + 1 or not checks
                    or [n for n, _ in checks] != list(range(before["physics_step"] + 1, after["physics_step"] + 1))
                    or any(ok for _, ok in checks[:-1]) or checks[-1][1] != after["success"]):
                raise RuntimeError("incomplete native action or judge trace")
            if after["done"]:
                break
            # Preserve native evaluation's per-row camera update. The last
            # observation at a chunk boundary is taken by capture().
            if row + 1 < rows and not stop():
                worker.observation()
    finally:
        env.scene = scene
        env.check_success = judge


def fixed_plan(spec, mode, chunks):
    """Freeze the instruction only. Reobserve and replan at every boundary."""
    from experiments.phase2.pi05_policy import SUBGOALS

    a, b = SUBGOALS[spec["case"]]
    prompt = {"task": spec["instruction"], "a": a, "b": b}[mode]
    limit = (spec["step_limit"] + 31) // 32
    count = limit if chunks is None else chunks
    if not prompt.strip() or type(count) is not int or not 1 <= count <= limit:
        raise ValueError("invalid fixed prompt or chunk budget")
    return (prompt,) * count


def run_policy(worker, spec, folder, args, reset, *, recovery=None, deadline=None, control=None):
    """Stream one decision at a time to the only process allowed to produce joint commands."""
    import select
    import subprocess
    from experiments.phase2.pi05_policy import SUBGOALS

    offset = 0
    if recovery is not None:
        offset, recovery_prompt = recovery
        if args.brain_site or args.fixed_prompt or not recovery_prompt.strip() or offset * 32 != reset["env"]["steps"]:
            raise ValueError("invalid recovery fork")
    baseline = json.loads((args.reset / f"frame-{offset}.json").read_text())
    if any(reset[key] != baseline[key] for key in ("case", "native", "objects_xyz_wxyz", "rgb", "measured")):
        raise ValueError("independent reset mismatch")
    cmd = [os.environ["OPENPI_PYTHON"], "-m", "experiments.phase2.pi05_policy", "--pipe",
           "--checkpoint", str(args.checkpoint), "--device", args.device]
    env = dict(os.environ, JAX_PLATFORMS="cpu", HF_HUB_OFFLINE="1",
               PYTHONPATH=os.environ.get("OPENPI_OVERLAY", ""))
    if args.device == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
    stop = folder / "STOP"
    started = time.monotonic()

    if deadline is None:
        deadline = started + 1200

    def stopped():
        return stop.exists() or time.monotonic() >= deadline

    brain = None
    if args.brain_site:
        from experiments.phase2.brain import Brain
        brain = Brain(args.brain_site, folder)
    script = SUBGOALS[spec["case"]]
    if recovery is not None:
        script = (recovery_prompt,) * args.chunks
    elif args.fixed_prompt:
        script = fixed_plan(spec, args.fixed_prompt, args.chunks)
        write_json(folder / "fixed.json", dict(case=spec["case"], mode=args.fixed_prompt,
                                               chunks=len(script), device=args.device,
                                               instruction_sha256=spec["instruction_sha256"]))
    previous = None
    cause = None
    with (folder / "actions.jsonl").open("x") as journal, subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        cwd=Path(cases.__file__).resolve().parent, env=env,
    ) as process:
        try:
            for turn in range((args.chunks if brain else len(script)) + 1):
                index = offset + turn
                state = worker.env_state()
                final = state["done"] or turn == (args.chunks if brain else len(script))
                if stopped():
                    break
                if brain:
                    step = brain.decide(spec, index, previous, stopped, final)
                    if step["op"] == "stop":
                        cause = "done" if state["done"] else "probe_limit" if final else "brain_stop"
                        break
                    prompt = step["instruction"]
                elif final:
                    break
                else:
                    prompt = script[turn]
                if stopped():
                    break
                frame = folder / f"frame-{index}.npz"
                request = dict(frame=str(frame), prompt=prompt, seed=42 + index)
                write_json(folder / f"request-{index}.json", request)
                print(json.dumps(request), file=process.stdin, flush=True)
                if not select.select([process.stdout], [], [], 300)[0]:
                    raise TimeoutError("no policy response")
                reply = json.loads(process.stdout.readline())
                write_json(folder / f"reply-{index}.json", reply)
                if (reply["frame"], reply["prompt"], reply["seed"]) != (frame.name, prompt, request["seed"]):
                    raise ValueError("policy reply mismatch")
                if (previous and previous["instruction"] != prompt
                        and reply["token_sha256"] == previous["token_sha256"]):
                    raise ValueError("token sequence unchanged after instruction update")
                if turn == 0 and control is not None:
                    from experiments.phase2.pi05_policy import verify_repeat
                    verify_repeat(control, reply)
                if recovery is None:
                    execute_chunk(worker, reply["actions"], args.rows, stopped, journal)
                else:
                    from experiments.phase2.pi05_policy import verified_actions
                    execute_chunk(worker, verified_actions(reply), args.rows, stopped, journal, measure_left=True)
                updated = capture(worker, spec, folder, index + 1)
                previous = dict(instruction=prompt, token_sha256=reply["token_sha256"],
                                executed_rows=updated["env"]["steps"] - state["steps"],
                                physics_steps=updated["env"]["physics_step"] - state["physics_step"])
                if not stopped() and (previous["executed_rows"] == 0 or previous["physics_steps"] == 0):
                    raise RuntimeError("no action feedback")
        except InterruptedError:
            if not stopped():
                raise
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=15)
        if process.returncode:
            raise RuntimeError("diagnostic policy failed")
    terminal = worker.env_state()
    if not stop.exists():
        write_json(stop, dict(cause="deadline" if stopped() else cause or ("done" if terminal["done"] else "probe_limit")))
    time.sleep(0.25)
    if terminal != worker.env_state():
        raise RuntimeError("motion after stop")
    write_json(folder / "terminal.json", dict(state=terminal, elapsed_s=time.monotonic() - started,
                                             policy_exited=True, diagnostic_only=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sim-write", action="store_true", help="enable the bounded policy probe")
    parser.add_argument("--reset", type=Path, help="earlier independent capture directory")
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--device", choices=["cpu", "cuda:0"], default="cpu")
    parser.add_argument("--rows", type=int, default=32)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fixed-prompt", choices=["task", "a", "b"],
                      help="no Brain, repeat original task or a fixed subgoal from reset")
    mode.add_argument("--brain-site", type=Path, help="dedicated private read-only XR site")
    parser.add_argument("--chunks", type=int, help="block budget for Brain or fixed prompt")
    args = parser.parse_args()
    if args.brain_site:
        if not args.sim_write or not args.chunks or args.chunks < 1 or args.rows != 32:
            parser.error("--brain-site requires --sim-write, a positive --chunks budget and 32 rows")
        args.brain_site = args.brain_site.resolve(strict=True)
    elif args.fixed_prompt:
        if not args.sim_write or args.rows != 32 or (args.chunks is not None and args.chunks < 1):
            parser.error("--fixed-prompt requires --sim-write, 32 rows and positive budget")
    elif args.chunks is not None:
        parser.error("--chunks requires --brain-site or --fixed-prompt")
    if args.sim_write:
        if not (args.reset and args.checkpoint and 1 <= args.rows <= 32):
            parser.error("--sim-write requires --reset, --checkpoint and 1..32 rows")
        args.reset = args.reset.resolve(strict=True)
        args.checkpoint = args.checkpoint.resolve(strict=True)
    folder = args.out.resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    ref = json.loads(args.reference.read_text())
    if ref["case"] not in OBJECTS:
        raise ValueError("probe supports B01 and C01 only")
    spec = cases.select(ref["case"])
    if args.fixed_prompt:
        fixed_plan(spec, args.fixed_prompt, args.chunks)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env

    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    worker = Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")
    try:
        if worker.args["embodiment"] != ["aloha-agilex"]:
            raise ValueError("expected Aloha-AgileX")
        worker.env.set_instruction(spec["instruction"])
        reset = capture(worker, spec, folder, 0)
        verify_reset(spec, ref, reset)
        print("Verified reset", spec["case"], reset["native"], flush=True)
        if args.sim_write:
            run_policy(worker, spec, folder, args, reset)
    finally:
        worker.close()


if __name__ == "__main__":
    main()

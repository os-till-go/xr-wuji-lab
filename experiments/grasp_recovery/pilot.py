"""Run one preregistered RoboTwin episode and retain its first attempt privately."""
import argparse
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import csv
import json
import multiprocessing
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

import numpy as np

import cases
from experiments.grasp_recovery import restaging
from experiments.phase2 import pi05_policy, robotwin_probe as probe


ROOT = Path(cases.__file__).resolve().parent
PAIRS = ROOT / "experiments/grasp-recovery/pairs.csv"
OBJECTS = dict(blocks_ranking_rgb=probe.OBJECTS["B01"], place_cans_plasticbox=probe.OBJECTS["C01"])


def roster():
    with PAIRS.open() as source:
        return {s["pair"]: dict(s, case=s["pair"], seed=int(s["seed"]), step_limit=int(s["step_limit"]))
                for s in csv.DictReader(source)}


@contextmanager
def model_pipe(command, env, log, deadline):
    with log.open("x") as stderr, subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=stderr, text=True) as process:
        def call(payload):
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("episode deadline")
            print(json.dumps(payload, allow_nan=False), file=process.stdin, flush=True)
            if not select.select([process.stdout], [], [], min(300, left))[0]:
                raise TimeoutError("model response timeout")
            line = process.stdout.readline()
            if not line:
                raise RuntimeError(f"model exited before reply ({log.name})")
            return json.loads(line)

        try:
            yield call
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=15)


@contextmanager
def video(worker, folder):
    """Record the existing observations. The index maps video frames to native rows."""
    original = worker.observation
    command = ["ffmpeg", "-loglevel", "error", "-nostdin", "-f", "rawvideo", "-pixel_format", "rgb24",
               "-video_size", "960x240", "-framerate", "12", "-i", "pipe:0", "-an", "-c:v", "libx264",
               "-pix_fmt", "yuv420p", "-preset", "veryfast", "-threads", "1", str(folder / "episode.mp4")]
    with (folder / "video-rows.csv").open("x", newline="") as index, subprocess.Popen(
            command, stdin=subprocess.PIPE) as encoder:
        writer = csv.writer(index)
        writer.writerow(["video_frame", "native_row", "physics_step"])
        count = 0

        def observation():
            nonlocal count
            obs = original()
            env = worker.env_state()
            strip = np.concatenate([obs["observation"][cam]["rgb"] for cam in probe.CAMERAS], axis=1)
            encoder.stdin.write(strip.tobytes())
            writer.writerow([count, env["steps"], env["physics_step"]])
            count += 1
            return obs

        worker.observation = observation
        try:
            yield
        finally:
            worker.observation = original
            encoder.stdin.close()
            if encoder.wait(timeout=30):
                raise RuntimeError("video encoder failed")


def append(path, event):
    with path.open("a") as stream:
        print(json.dumps(event, allow_nan=False), file=stream, flush=True)


def episode(worker, spec, arm, folder, checkpoint, cost, *, fault=None):
    from experiments.grasp_recovery.monitor import Monitor

    def capture(index):
        return probe.capture(worker, spec, folder, index, object_names=OBJECTS[spec["task"]])

    first = capture("intake")
    started = time.monotonic() - max(0, (time.time_ns() - first["timestamp_ns"]) / 1e9)
    deadline = started + 1200
    cost["first_observation_ns"] = first["timestamp_ns"]
    probe.write_json(folder / "clock.json", dict(first_observation_ns=first["timestamp_ns"], window_s=1200))
    cases.verify_start(spec, first["env"])
    if worker.args["embodiment"] != ["aloha-agilex"] or first["env"]["instruction"] != spec["instruction"]:
        raise ValueError("incorrect reset")
    stopped = lambda: (folder / "STOP").exists() or time.monotonic() >= deadline
    writer = fault.executor_type if fault is not None else restaging.Executor
    executor = writer(worker, folder, spec["instruction"], stopped)
    env = dict(os.environ, HF_HUB_OFFLINE="1", OMP_NUM_THREADS="4", MKL_NUM_THREADS="4",
               OPENBLAS_NUM_THREADS="1", JAX_PLATFORMS="cpu", CUDA_VISIBLE_DEVICES="",
               PYTHONPATH=os.environ.get("OPENPI_OVERLAY", ""))
    cmd = [env["OPENPI_PYTHON"], "-m", "experiments.phase2.pi05_policy", "--device", "cpu",
           "--pipe", "--checkpoint", str(checkpoint)]
    with ExitStack() as stack:
        journal = stack.enter_context((folder / "actions.jsonl").open("x+"))
        predict = stack.enter_context(model_pipe(cmd, env, folder / "policy.log", deadline))
        detect = None
        if spec["task"] == "place_cans_plasticbox":
            cmd = [os.environ["SAM3_PYTHON"], "-m", "experiments.grasp_recovery.can_detector",
                   "--checkpoint", os.environ["SAM3_CHECKPOINT"]]
            segment = stack.enter_context(model_pipe(cmd, dict(os.environ, PYTHONPATH="", HF_HUB_OFFLINE="1"),
                                                     folder / "detector.log", deadline))
            def detect(images):
                if any(probe.digest(rgb) != prediction["rgb"][k] for k, rgb in images.items()):
                    raise ValueError("detector camera mismatch")
                return prediction["detections"]

            # Model loading and the first CUDA kernels count against the task clock.
            # Reobserve at the same physical row once the observing process is ready.
            warmup = segment(dict(frame=str(folder / "frame-intake.npz")))
            if warmup["rgb"] != first["rgb"]:
                raise ValueError("detector warmup input mismatch")
        monitor = Monitor(spec["task"], detect=detect)
        frames = {}
        frame = capture(0)
        commands = dict(left=frame["native"][6], right=frame["native"][13])
        skill_target = None
        index = 0
        while True:
            state = frame["env"]
            row = state["steps"]
            frames[row] = frame
            if state["done"]:
                return "native_terminal"
            if stopped():
                return "deadline" if time.monotonic() >= deadline else "stop"
            previous = deepcopy(monitor)
            for sample in range(2):
                path = folder / f"frame-{index}.npz"
                with np.load(path, allow_pickle=False) as arrays:
                    images = {v: arrays[k].transpose(1, 2, 0) for k, v in pi05_policy.CAMERAS.items()}
                if detect is not None:
                    prediction = segment(dict(frame=str(path)))
                    if prediction["frame"] != path.name or prediction["rgb"] != frame["rgb"]:
                        raise ValueError("detector reply does not match current image")
                    probe.write_json(folder / f"detections-{path.stem}.json", prediction)
                measured = {side: {k: frame["measured"][side][k] for k in ("end_pose", "joints_pos", "gripper")}
                            for side in probe.SIDES}
                decision = monitor.observe(row=row, images=images, commands=commands, measured=measured,
                                           captured_ns=frame["timestamp_ns"], now_ns=time.time_ns(),
                                           receipt="complete", block_end=True)
                missing_target = executor.state == "await_handback" and not monitor.visible(images, skill_target)
                if sample or decision["state"] != "unknown" and not missing_target:
                    break
                append(folder / "supplement.jsonl", dict(row=row, decision=decision, rgb=frame["rgb"],
                                                         missing_handback_target=missing_target))
                for source in (path, path.with_suffix(".json"), folder / f"detections-{path.stem}.json"):
                    if source.exists():
                        source.rename(source.with_stem(source.stem + "-first"))
                monitor = previous
                frame = capture(index)
                frames[row] = frame
            append(folder / "monitor.jsonl", dict(row=row, **decision))
            if executor.state == "await_handback":
                # Both a new frame and visibility of the same target are required.
                executor.handback(frame, target_visible=monitor.visible(images, skill_target))
            start = journal.tell()
            actual = fault.advance(executor, frame, journal) if fault is not None else None
            if actual is None and arm == "B" and decision["eligible"] and skill_target is None:
                anchor = frames.get(decision["anchor_row"])
                if anchor is not None:
                    try:
                        _, needed, _ = restaging.plan(frame, decision["side"], anchor, executor.trail)
                        if needed > state["step_limit"] - row:
                            raise ValueError("insufficient remaining native rows")
                    except ValueError as exc:
                        append(folder / "withheld.jsonl", dict(row=row, reason=str(exc)))
                    else:
                        actual = executor.restage(frame, side=decision["side"], staging=anchor,
                                                  target=decision["target"], journal=journal)
                        skill_target = decision["target"]
                else:
                    append(folder / "withheld.jsonl", dict(row=row, reason="missing witnessed anchor"))
            if actual is None:
                turn = cost["policy_requests"]
                request = dict(frame=str(path), prompt=spec["instruction"], seed=42 + turn)
                probe.write_json(folder / f"request-{index}.json", request)
                cost["policy_requests"] += 1
                reply = predict(request)
                probe.write_json(folder / f"reply-{index}.json", reply)
                actual = executor.policy(frame, path.name, reply, min(32, state["step_limit"] - row),
                                         journal, seed=request["seed"])
            journal.seek(start)
            dispatched = [json.loads(line) for line in journal]
            if len(dispatched) != actual["rows"]:
                raise RuntimeError("journal and receipt disagree")
            last = dispatched[-1]["action"]
            commands = dict(left=float(np.clip(last[6], 0, 1)), right=float(np.clip(last[13], 0, 1)))
            index += 1
            frame = capture(index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", required=True, choices=list(roster()))
    parser.add_argument("--arm", required=True, choices=["A", "B"])
    parser.add_argument("--out", required=True, type=Path, help="private cohort root, common to all eight attempts")
    parser.add_argument("--checkpoint", required=True, type=Path)
    args = parser.parse_args()
    spec = roster()[args.pair]
    checkpoint = args.checkpoint.resolve(strict=True)
    folder = args.out.resolve() / args.pair / args.arm
    if args.arm == spec["second"] and not (folder.parent / spec["first"] / "outcome.json").is_file():
        parser.error("the preregistered first arm has no outcome yet")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    cost = dict(start_ns=time.time_ns(), pair=spec["pair"], arm=args.arm, seed=spec["seed"],
                automatic_resets=1, manual_resets=0, policy_requests=0)
    probe.write_json(folder / "attempt.json", cost)
    child = multiprocessing.get_context("spawn").Process(target=run_attempt,
                    args=(spec, args.arm, folder, checkpoint, cost))
    child.start()
    cause = supervise(child, folder)
    if not (folder / "outcome.json").exists():
        # Native simulator exits and signals may bypass Python's finally blocks.
        events = folder / "executor.jsonl"
        pending = False
        if events.exists():
            for line in events.read_text().splitlines():
                try:
                    kind = json.loads(line)["event"]
                except (KeyError, ValueError):
                    pending = True
                    break
                if kind in ("intent", "receipt", "unknown_receipt", "cancelled_before_first_row"):
                    pending = kind in ("intent", "unknown_receipt")
        status = "timeout" if cause == "deadline" else "infrastructure_interruption"
        if (folder / "clock.json").is_file():
            cost["first_observation_ns"] = json.loads((folder / "clock.json").read_text())["first_observation_ns"]
        cost.update(status="unknown_receipt" if pending else status, stop_cause=cause,
                    error=f"child exit {child.exitcode}", state=None, end_ns=time.time_ns(),
                    policy_requests=len(list(folder.glob("request-*.json"))))
        probe.write_json(folder / "outcome.json", cost)
    if child.exitcode:
        raise SystemExit(1)


def supervise(child, folder):
    # A hung native renderer or partial pipe response can block the simulation thread.
    # Only the private session created by this child is eligible for termination.
    setup_until = time.monotonic() + 600
    task_until = None
    stopping = None
    cause = None
    while child.is_alive():
        child.join(timeout=1)
        if not child.is_alive():
            break
        if task_until is None:
            try:
                clock = json.loads((folder / "clock.json").read_text())
            except (FileNotFoundError, ValueError):
                clock = None
            if clock:
                remaining = clock["window_s"] - (time.time_ns()-clock["first_observation_ns"])/1e9
                task_until = time.monotonic() + remaining
        if stopping is None:
            expired = time.monotonic() >= (task_until if task_until is not None else setup_until)
            queue_stop = (folder.parent.parent / "STOP").exists()
            if expired or queue_stop or (folder / "STOP").exists():
                cause = "deadline" if expired and task_until else "setup_timeout" if expired else "stop"
                (folder / "STOP").touch()
                stopping = time.monotonic()
        elif time.monotonic() >= stopping + 10:
            try:
                if os.getpgid(child.pid) == child.pid:
                    os.killpg(child.pid, signal.SIGTERM)
                    child.join(5)
                    if child.is_alive():
                        os.killpg(child.pid, signal.SIGKILL)
                else:
                    child.terminate()
            except ProcessLookupError:
                pass
            child.join()
    return cause


def run_attempt(spec, arm, folder, checkpoint, cost):
    os.setsid()
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(ROOT / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env
    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    worker = None
    status = "infrastructure_interruption"
    try:
        worker = Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")
        worker.env.set_instruction(spec["instruction"])
        with video(worker, folder):
            status = episode(worker, spec, arm, folder, checkpoint, cost)
    except Exception as exc:
        cost["error"] = f"{type(exc).__name__}: {exc}"
        if worker is not None and getattr(getattr(worker, "_grasp_writer", None), "state", None) == "unknown_receipt":
            status = "unknown_receipt"
        elif isinstance(exc, TimeoutError):
            status = "timeout"
        elif worker is not None and getattr(getattr(worker, "_grasp_writer", None), "state", None) in (
                "await_handback", "unverified_skill"):
            status = "unverified_handback"
        raise
    finally:
        end = worker.env_state() if worker is not None else None
        if worker is not None:
            worker.close()
        end_ns = time.time_ns()
        if "first_observation_ns" in cost and end_ns >= cost["first_observation_ns"] + 1200*10**9:
            cost["stop_cause"] = "deadline"
            if status in ("infrastructure_interruption", "stop"):
                status = "timeout"
        elif (folder / "STOP").exists():
            cost["stop_cause"] = "stop"
            if status == "infrastructure_interruption":
                status = "stop"
        cost.update(status=status, state=end, end_ns=end_ns)
        probe.write_json(folder / "outcome.json", cost)
    print(status, flush=True)


if __name__ == "__main__":
    main()

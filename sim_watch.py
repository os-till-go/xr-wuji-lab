"""Local, single-episode RAP diagnostics. Also copied into the private worker."""
import argparse
import json
import os
from pathlib import Path
import sys
import time


def memory():
    """Linux host estimate, not a measurement of available GPU or cgroup memory."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def request_stop(folder, cause="operator"):
    """An irreversible, per-run marker shared by the adapter and physics worker."""
    marker = folder / "STOP"
    try:
        with marker.open("x", encoding="utf8") as f:
            json.dump(dict(cause=cause, unix_ns=time.time_ns(), mono_ns=time.monotonic_ns()), f)
    except FileExistsError:
        pass


def check_window(folder, deadline_ns):
    try:
        (folder / "STOP").stat()
    except FileNotFoundError:
        pass
    else:
        raise RuntimeError("episode stopped; no more simulation writes")
    if deadline_ns and time.monotonic_ns() >= deadline_ns:
        request_stop(folder, "episode_timeout")
        raise TimeoutError("episode deadline reached")


class Trace:
    def __init__(self, folder, action, deadline_ns=None):
        self.deadline_ns = deadline_ns
        self.path = folder / "motion.jsonl"
        self.action = action

    def emit(self, event, **values):
        row = dict(action=self.action, event=event, mono_ns=time.monotonic_ns(),
                   unix_ns=time.time_ns(), **values)
        with self.path.open("a", encoding="utf8") as f:
            f.write(json.dumps(row, allow_nan=False) + "\n")

    def checkpoint(self, step):
        try:
            check_window(self.path.parent, self.deadline_ns)
        except (RuntimeError, OSError):
            self.emit("interrupted", step=step)
            raise

    def tick(self, step):
        if step % 100 == 0:
            self.emit("progress", step=step, available_kib=memory())


def terminal_recording(env, trace, result, before, state):
    """Capture the three final views on the worker thread before another command."""
    import base64
    import hashlib
    from io import BytesIO
    import uuid
    from PIL import Image

    step = env.steps
    episode = state["episode_id"]
    if (not trace.action or step <= before or state["physics_step"] != step
            or result["executed_steps"] != step - before or result["episode_id"] != episode):
        raise ValueError("action boundary mismatch")
    cameras = {"head_camera": "camera.front", "left_camera": "camera.left_wrist",
               "right_camera": "camera.right_wrist"}
    snap = env.snapshot(["left", "right"], {key: ["rgb"] for key in cameras})
    if (env.steps != step or set(snap["cameras"]) != set(cameras)
            or type(snap["timestamp_unix_ns"]) is not int or snap["timestamp_unix_ns"] <= 0
            or any(snap["arms"][side]["episode_id"] != episode or
                   snap["arms"][side]["simulation_step"] != step for side in ("left", "right"))):
        raise ValueError("unmatched terminal observation")
    recording_id = uuid.uuid4().hex
    folder = trace.path.parent / "terminal-frames" / recording_id
    decoded = {}
    for native, camera in cameras.items():
        data = base64.b64decode(snap["cameras"][native]["rgb"], validate=True)
        if len(data) > 2_000_000:
            raise ValueError("oversize terminal image")
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            image.load()
        decoded[camera] = data
    check_window(trace.path.parent, trace.deadline_ns)
    folder.mkdir(parents=True)
    frames = []
    for camera, data in decoded.items():
        path = folder / (camera + ".png")
        with path.open("xb") as stream:
            stream.write(data)
        frames.append(dict(camera=camera, path=str(path), sha256=hashlib.sha256(data).hexdigest(),
                           sample_phase="post_action", physics_step=step,
                           timestamp_unix_ns=str(snap["timestamp_unix_ns"])))
    return dict(status="saved", recording_id=recording_id, action_id=trace.action,
                episode_id=episode, physics_step=step, keyframes=frames,
                files=[dict(camera=f["camera"], path=f["path"]) for f in frames])


def run_worker(env, params):
    """Persist the native verdict inside the worker before sending its reply."""
    trace = Trace(Path(__file__).resolve().parents[4], params["lab_action"], params.get("lab_deadline_ns"))
    env.lab_trace = trace
    before = env.steps
    action_count = env.env.take_action_cnt
    trace.emit("worker_start", step=before, available_kib=memory())
    try:
        trace.checkpoint(before)
        result = env.execute(params["targets"])
    except ValueError as exc:
        # A confirmed rejection before stepping (e.g. IK) can be replanned.
        if env.steps != before or env.env.take_action_cnt != action_count or env.env_state()["done"]:
            raise
        trace.emit("rejected", step=before)
        return {"lab_rejected": str(exc)}
    state = env.env_state()
    trace.emit("judgment", step=env.steps, episode=state["episode_id"],
               done=state["done"], success=state["success"], completion=result["completion"],
               available_kib=memory())
    # A missing image cannot turn a completed action into a retryable error.
    if "recording" not in result:
        try:
            check_window(trace.path.parent, trace.deadline_ns)
            result["recording"] = terminal_recording(env, trace, result, before, state)
        except Exception as exc:
            result["recording"] = dict(status="unavailable", action_id=trace.action,
                                       keyframe_error=f"terminal observation failed ({type(exc).__name__})")
    return result


class Gate:
    """One serialized RAP motion. A late reply cannot re-enable an uncertain run."""
    def __init__(self, folder, window, episode_s=1200, require_platform=False):
        self.deadline_ns = None
        self.episode_s = episode_s
        self.require_platform = require_platform
        self.folder, self.window = folder, window
        self.blocked = False
        self.seen = set()

    def check_start(self, worker):
        import base64
        import hashlib
        import io
        from PIL import Image

        expected = json.loads((self.folder / "reference.json").read_text(encoding="utf8"))
        state = worker.call("env_state")
        for field in ("task", "seed", "step_limit"):
            if state.get(field) != expected[field]:
                raise ValueError(f"wrong {field} at simulation start")
        if (state.get("physics_step") != 0 or state.get("steps") != 0 or state.get("done") is not False
                or state.get("instruction") not in (None, "", expected["instruction"])):
            raise ValueError("not a fresh matching episode")
        cameras = {"head_camera": "head", "left_camera": "left_wrist", "right_camera": "right_wrist"}
        snap = worker.call("snapshot", arms=["left", "right"], cameras={k: ["rgb"] for k in cameras})
        for key, view in cameras.items():
            data = base64.b64decode(snap["cameras"][key]["rgb"], validate=True)
            with Image.open(io.BytesIO(data)) as image:
                rgb = image.convert("RGB")
                header = f"uint8{(rgb.height, rgb.width, 3)}".encode("ascii")
                digest = hashlib.sha256(header + rgb.tobytes()).hexdigest()
            if digest != expected["reset_camera_rgb_sha256"][view]:
                raise ValueError(f"reset image mismatch: {view}")
        if snap["arms"] != expected["arms"]:
            raise ValueError("reset arm state mismatch")
        self.deadline_ns = time.monotonic_ns() + self.episode_s * 1_000_000_000
        Trace(self.folder, None).emit("ready", window_s=self.window, episode_s=self.episode_s,
                                      require_platform=self.require_platform, available_kib=memory())
        with (self.folder / "reset_verified").open("x", encoding="ascii") as f:
            f.write(str(self.deadline_ns))

    def listening(self):
        check_window(self.folder, self.deadline_ns)
        (self.folder / "rap_listening").touch(exist_ok=False)

    def runtime_close(self):
        """Keep the write latch during local teardown without recording an RPC."""
        self.blocked = True
        request_stop(self.folder, "runtime_close")

    def stop(self):
        self.blocked = True
        request_stop(self.folder, "rap_stop")
        # The first STOP cause is immutable. Record a later inbound RAP Stop
        # separately so a local timeout cannot mask an in-flight platform stop.
        try:
            (self.folder / "rap_stop_seen").touch(exist_ok=False)
        except FileExistsError:
            pass

    def record_stop(self, status, reason):
        """Record the server result without claiming client delivery or idle."""
        outcome = status.WhichOneof("outcome")
        stopped = outcome == "stopped" or (outcome == "result" and
                                           "stopped" in status.result and status.result["stopped"] is True)
        row = dict(mono_ns=time.monotonic_ns(), unix_ns=time.time_ns(),
                   request_id=status.request_id, operation_id=status.operation_id,
                   ownership_handoff=reason == "platform ownership handoff",
                   status=status.status, outcome=outcome, stopped=stopped)
        try:
            with (self.folder / "rap-stop.jsonl").open("a", encoding="utf8") as stream:
                stream.write(json.dumps(row) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            # A logging fault must never change a completed Stop into a retry.
            print(f"RAP Stop evidence unavailable: {exc}", file=sys.stderr, flush=True)

    def execute(self, worker, targets, context):
        check_window(self.folder, self.deadline_ns)
        if self.require_platform and not (self.folder / "platform_verified").is_file():
            raise RuntimeError("platform preflight incomplete")
        if self.blocked:
            raise RuntimeError("simulation write locked; inspect motion.jsonl, do not resend")
        key = context.request_id or context.action_id
        if key in self.seen:
            raise ValueError("duplicate motion request")
        context.checkpoint()
        self.seen.add(key)
        self.blocked = True
        trace = Trace(self.folder, context.action_id)
        start = time.monotonic()
        trace.emit("dispatch", request_id=context.request_id, window_s=self.window)
        try:
            check_window(self.folder, self.deadline_ns)
            result = worker.call("execute", targets=targets, lab_action=context.action_id,
                                 lab_deadline_ns=self.deadline_ns)
            check_window(self.folder, self.deadline_ns)
            elapsed = time.monotonic() - start
            rejected = "lab_rejected" in result
            if not rejected and result.get("completion") not in ("not_reached", "commands_sent", "target_reached"):
                raise RuntimeError("unrecognized worker reply")
        except Exception as exc:
            request_stop(self.folder, "uncertain_reply")
            trace.emit("locked", cause=type(exc).__name__, channel_closed=getattr(worker, "closed", False))
            raise
        if context.cancelled.is_set() or elapsed >= self.window:
            request_stop(self.folder, "cancelled" if context.cancelled.is_set() else "late_reply")
            trace.emit("locked", cause="cancelled" if context.cancelled.is_set() else "late_reply",
                       elapsed_s=elapsed)
            raise TimeoutError("motion window closed; inspect native judgment, do not resend")
        trace.emit("reply", elapsed_s=elapsed, rejected=rejected)
        self.blocked = False
        if rejected:
            raise ValueError(result["lab_rejected"])
        return result


def status(folder):
    path = folder / "motion.jsonl"
    last, judgment, start = None, None, None
    with path.open(encoding="utf8") as f:
        for line in f:
            if not line.endswith("\n"):
                raise ValueError("partial motion record; recheck read-only, do not resend")
            row = json.loads(line)
            if row["event"] == "dispatch":
                start, judgment = row, None
            if row["event"] == "judgment":
                judgment = row
            last = row
    if not last:
        raise ValueError("no motion events")
    result = dict(last=last, judgment=judgment, stop_requested=(folder / "STOP").exists(),
                  platform_verified=(folder / "platform_verified").is_file())
    if result["stop_requested"]:
        try:
            stop = json.loads((folder / "STOP").read_text(encoding="utf8"))
            result["stop_cause"] = stop["cause"]
            if judgment:
                result["judgment_after_stop"] = judgment["mono_ns"] >= stop["mono_ns"]
        except (OSError, ValueError, KeyError):
            result["stop_cause"] = "unknown"
    if start:
        result["request_id"] = start["request_id"]
        if last["event"] not in ("locked", "reply"):
            result["pending_s"] = max(0, (time.time_ns() - start["unix_ns"]) / 1e9)
            result["window_exceeded"] = result["pending_s"] >= start["window_s"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read local telemetry without calling the worker")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--stop", action="store_true", help="Latch this monitored simulator run only")
    args = parser.parse_args()
    if args.stop:
        if not (args.folder / "reset_verified").is_file():
            parser.error("expected a monitored simulation run")
        request_stop(args.folder)
    print(json.dumps(status(args.folder), indent=2))

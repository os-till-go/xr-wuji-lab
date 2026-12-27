"""Local, single-episode RAP diagnostics. Also copied into the private worker."""
import argparse
import json
from pathlib import Path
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


class Trace:
    def __init__(self, folder, action):
        self.path = folder / "motion.jsonl"
        self.action = action

    def emit(self, event, **values):
        row = dict(action=self.action, event=event, mono_ns=time.monotonic_ns(),
                   unix_ns=time.time_ns(), **values)
        with self.path.open("a", encoding="utf8") as f:
            f.write(json.dumps(row, allow_nan=False) + "\n")

    def tick(self, step):
        if step % 100 == 0:
            self.emit("progress", step=step, available_kib=memory())


def run_worker(env, params):
    """Persist the native verdict inside the worker before sending its reply."""
    trace = Trace(Path(__file__).resolve().parents[4], params["lab_action"])
    env.lab_trace = trace
    before = env.steps
    action_count = env.env.take_action_cnt
    trace.emit("worker_start", step=before, available_kib=memory())
    try:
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
    return result


class Gate:
    """One serialized RAP motion. A late reply cannot re-enable an uncertain run."""
    def __init__(self, folder, window):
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
        Trace(self.folder, None).emit("ready", window_s=self.window, available_kib=memory())

    def execute(self, worker, targets, context):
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
            result = worker.call("execute", targets=targets, lab_action=context.action_id)
            elapsed = time.monotonic() - start
            rejected = "lab_rejected" in result
            if not rejected and result.get("completion") not in ("not_reached", "commands_sent", "target_reached"):
                raise RuntimeError("unrecognized worker reply")
        except Exception as exc:
            trace.emit("locked", cause=type(exc).__name__, channel_closed=getattr(worker, "closed", False))
            raise
        if context.cancelled.is_set() or elapsed >= self.window:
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
    result = dict(last=last, judgment=judgment)
    if start:
        result["request_id"] = start["request_id"]
        if last["event"] not in ("locked", "reply"):
            result["pending_s"] = max(0, (time.time_ns() - start["unix_ns"]) / 1e9)
            result["window_exceeded"] = result["pending_s"] >= start["window_s"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read local telemetry without calling the worker")
    parser.add_argument("folder", type=Path)
    print(json.dumps(status(parser.parse_args().folder), indent=2))

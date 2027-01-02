"""Single writer for native RoboTwin policy and one local empty-hand restaging move."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import threading
import time

import numpy as np

from experiments.grasp_recovery import route
from experiments.phase2 import pi05_policy, robotwin_probe as probe


_CLAIM = threading.Lock()
SKILL_ROWS = 12
CLOSED = 0.16
OPEN = 0.80
MAX_ANGLE = 0.50  # radians on any active joint
MAX_TRAVEL = 0.15  # metres between the current TCP and the observed open pose
JOINT_TOL = 0.05
TCP_TOL = 0.015
FRAME_KEYS = ("episode_id", "task", "seed", "instruction", "step_limit", "steps", "physics_step")


def boundary(env):
    return tuple(env[k] for k in FRAME_KEYS)


def fingerprint(frame):
    public = [boundary(frame["env"]), frame["timestamp_ns"], frame["native"], frame["rgb"], frame["measured"]]
    return hashlib.sha256(json.dumps(public, sort_keys=True, allow_nan=False).encode()).hexdigest()


def arm(frame, side):
    values = frame["measured"][side]
    joints = np.asarray(values["joints_pos"], dtype=float)
    xyz = np.asarray(values["end_pose"][:3], dtype=float)
    opening = float(values["gripper"])
    if (joints.shape != (6,) or xyz.shape != (3,) or not np.isfinite(joints).all()
            or not np.isfinite(xyz).all() or not 0 <= opening <= 1):
        raise ValueError("invalid measured arm")
    return joints, xyz, opening


def endpoints(frame, side, staging):
    if side not in probe.SIDES:
        raise ValueError("unknown active arm")
    offset = 0 if side == "left" else 7
    current, xyz, opening = arm(frame, side)
    goal, anchor_xyz, anchor_open = arm(staging, side)
    native = np.array(frame["native"], dtype=float)
    if (native.shape != (14,) or not np.isfinite(native).all()
            or not 0 <= native[offset + 6] <= CLOSED or opening > CLOSED
            or anchor_open < OPEN or staging["native"][offset + 6] < OPEN):
        raise ValueError("gripper state outside the observed empty-to-open envelope")
    return native, offset, current, xyz, goal, anchor_xyz


def skill_actions(frame, side, staging):
    native, offset, current, xyz, goal, anchor_xyz = endpoints(frame, side, staging)
    if (np.max(abs(current - goal)) > MAX_ANGLE or np.linalg.norm(xyz - anchor_xyz) > MAX_TRAVEL
            or anchor_xyz[2] < xyz[2] - 0.01):
        raise ValueError("restaging outside the verified local open-pose envelope")
    actions = np.tile(native, (32, 1))
    # Return over ten native qpos rows and allow two rows for the gripper to settle.
    progress = np.clip(np.arange(1, SKILL_ROWS + 1)[:, None] / (SKILL_ROWS - 2), 0, 1)
    actions[:SKILL_ROWS, offset:offset + 6] = current + progress * (goal - current)
    actions[:SKILL_ROWS, offset + 6] = native[offset + 6] + progress[:, 0] * (1.0 - native[offset + 6])
    return actions


def plan(frame, side, staging, trail):
    native, offset, current, xyz, goal, anchor_xyz = endpoints(frame, side, staging)
    if (np.max(abs(current - goal)) <= MAX_ANGLE and np.linalg.norm(xyz - anchor_xyz) <= MAX_TRAVEL
            and anchor_xyz[2] >= xyz[2] - 0.01):
        return skill_actions(frame, side, staging), SKILL_ROWS, None
    first, last = staging["env"]["steps"], frame["env"]["steps"]
    if trail.get(first) != staging["measured"] or trail.get(last) != frame["measured"]:
        raise ValueError("missing witnessed route endpoints")
    path = route.path(trail, side, first, last)
    selected = [last] * route.OPEN_ROWS + path.rows[1:] + [first] * route.SETTLE_ROWS
    actions = np.tile(native, (32, 1))
    for i, row in enumerate(selected):
        actions[i, offset:offset+6] = trail[row][side]["joints_pos"]
        u = min(1., (i + 1) / route.OPEN_ROWS)
        actions[i, offset+6] = native[offset+6] + u * (1. - native[offset+6])
    return actions, len(selected), selected


class PolicyJournal:
    """Preserve the measured path that this episode actually traversed."""

    def __init__(self, stream, worker, trail):
        self.stream, self.worker, self.trail = stream, worker, trail

    def write(self, line):
        row = json.loads(line)
        key = row["env"]["steps"]
        if key in self.trail:
            raise ValueError("duplicate measured policy row")
        measured = {side: self.worker.state(side)["arm"] for side in probe.SIDES}
        self.trail[key] = measured
        row["measured"] = measured
        self.stream.write(json.dumps(row, allow_nan=False) + "\n")

    def flush(self):
        self.stream.flush()


class SkillJournal:
    """Persist active-arm feedback before allowing another native skill row."""

    def __init__(self, journal, worker, side, frame, staging, route_points=None):
        self.stream = journal
        self.worker = worker
        self.side = side
        self.offset = 0 if side == "left" else 7
        self.route_points = iter(route_points) if route_points is not None else None
        self.start = arm(frame, side)[1]
        self.floor = min(self.start[2], arm(staging, side)[1][2]) - TCP_TOL

    def write(self, line):
        row = json.loads(line)
        measured = self.worker.state(self.side)["arm"]
        row["skill_measured"] = measured
        self.stream.write(json.dumps(row, allow_nan=False) + "\n")
        self.stream.flush()
        joints, xyz, _ = arm({"measured": {self.side: measured}}, self.side)
        target = np.asarray(row["action"][self.offset:self.offset + 6])
        ok = row["plan"]["ok"][self.offset // 7]
        if self.route_points is None:
            outside = np.linalg.norm(xyz - self.start) > MAX_TRAVEL + TCP_TOL
        else:
            expected = np.asarray(next(self.route_points))
            outside = np.linalg.norm(xyz - expected) > TCP_TOL or np.max(abs(joints - target)) > JOINT_TOL
        if not ok and np.max(abs(joints - target)) > JOINT_TOL or xyz[2] < self.floor or outside:
            raise RuntimeError("local native path or planner outside restaging envelope")

    def flush(self):
        self.stream.flush()


class Executor:
    """All motion is synchronous; an interrupted or unverified dispatch permanently closes this session."""

    def __init__(self, worker, episode_dir, original_prompt, stopped):
        self.worker = worker
        self.folder = Path(episode_dir)
        self.prompt = original_prompt
        self.stopped = stopped
        state = worker.env_state()
        if not original_prompt.strip() or original_prompt != state["instruction"]:
            raise ValueError("episode instruction mismatch")
        self.events = self.folder / "executor.jsonl"
        with _CLAIM:
            if getattr(worker, "_grasp_writer", None) is not None:
                raise ValueError("simulation worker already owned")
            self.events.touch(mode=0o600, exist_ok=False)
            worker._grasp_writer = self
        self._mutex = threading.Lock()
        self.state = "policy" if state["steps"] == state["physics_step"] == 0 else "unverified_prefix"
        self._current = boundary(state)
        self._observed = {}
        self.trail = {state["steps"]: {s: worker.state(s)["arm"] for s in probe.SIDES}}
        self._last_stamp = -1
        self._minimum_stamp = -1
        self._seed = 42
        self._used = False
        self._goal = None
        self._last_op = None
        self._event("acquired", row=state["steps"], physics=state["physics_step"])

    def _event(self, kind, **data):
        with self.events.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(dict(event=kind, timestamp_ns=time.time_ns(), **data), allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    @contextmanager
    def _exclusive(self):
        if not self._mutex.acquire(blocking=False):
            raise RuntimeError("native writer busy")
        try:
            if self.stopped():
                self._stop_before_dispatch()

            yield
        finally:
            self._mutex.release()

    def _stop_before_dispatch(self):
        if self.state != "stopped":
            self._event("stopped_before_dispatch", row=self._current[-2], physics=self._current[-1])
        self.state = "stopped"
        raise InterruptedError("episode stopped before dispatch")

    def _check(self, frame):
        state = self.worker.env_state()
        if (boundary(state) != self._current or boundary(frame["env"]) != self._current or state["done"]
                or frame["timestamp_ns"] < self._minimum_stamp):
            raise ValueError("stale or terminal observation")
        if any(self.worker.state(side)["arm"] != frame["measured"][side] for side in probe.SIDES):
            raise ValueError("observation disagrees with live arm measurements")
        return state

    def _timely(self, frame):
        from experiments.grasp_recovery.monitor import MAX_AGE_NS
        if not 0 <= time.time_ns() - frame["timestamp_ns"] <= MAX_AGE_NS:
            raise ValueError("stale camera at ownership change")

    def _dispatch(self, operation, frame, actions, rows, journal, **data):
        state = self._check(frame)
        if type(rows) is not int or not 1 <= rows <= min(32, state["step_limit"] - state["steps"]):
            raise ValueError("native row budget exhausted")
        if self.stopped():
            self._stop_before_dispatch()
        self.state = "dispatching"
        before = time.time_ns()
        self._event("intent", operation=operation, requested=rows, row=state["steps"],
                    physics=state["physics_step"], observation=fingerprint(frame), **data)
        try:
            probe.execute_chunk(self.worker, actions, rows, self.stopped, journal)
            end = self.worker.env_state()
            actual = end["steps"] - state["steps"]
            stop_after = self.stopped()
            if actual == 0 and end["physics_step"] == state["physics_step"] and stop_after:
                self.state = "stopped"
                self._event("cancelled_before_first_row", operation=operation, row=end["steps"],
                            physics=end["physics_step"])
                raise InterruptedError("episode stopped before first native row")
            if (actual < 1 or actual > rows or end["physics_step"] <= state["physics_step"]
                    or actual != rows and not end["done"]):
                raise InterruptedError("incomplete native dispatch")
            result = dict(operation=operation, status="terminal" if end["done"] else "completed", rows=actual,
                          start_row=state["steps"], end_row=end["steps"], start_physics=state["physics_step"],
                          end_physics=end["physics_step"])
            self._event("receipt", **result)
        except BaseException:
            if self.state == "stopped":
                raise
            self.state = "unknown_receipt"
            self._event("unknown_receipt", operation=operation, start_row=state["steps"])
            raise
        self._last_op = operation
        self._last_stamp = frame["timestamp_ns"]
        self._minimum_stamp = max(self._last_stamp + 1, before)
        self._current = boundary(end)
        if stop_after:
            self.state = "stopped"
            self._event("stopped_after_receipt", operation=operation, row=end["steps"], physics=end["physics_step"])
            raise InterruptedError("episode stopped after completed native receipt")
        self.state = "terminal" if end["done"] else "await_handback" if operation == "restage" else "policy"
        return result

    def policy(self, frame, frame_name, reply, rows, journal, *, seed=None):
        with self._exclusive():
            if self.state != "policy":
                raise ValueError("policy does not own the episode")
            self._check(frame)
            path = self.folder / Path(frame_name).name
            if (path.suffix != ".npz" or reply["frame"] != path.name
                    or reply["prompt"] != self.prompt or reply["seed"] != self._seed
                    or seed is not None and seed != self._seed or not reply["images"]):
                raise ValueError("stale policy reply, wrong instruction or seed")
            record = json.loads(path.with_suffix(".json").read_text())
            if fingerprint(record) != fingerprint(frame):
                raise ValueError("policy file differs from live observation")
            inputs = pi05_policy.observation(path, self.prompt)
            if reply.get("input_id") != pi05_policy.observation_id(path, inputs):
                raise ValueError("policy reply is bound to a different observation")
            actions = pi05_policy.verified_actions(reply)
            native_log = PolicyJournal(journal, self.worker, self.trail)
            result = self._dispatch("policy", frame, actions, rows, native_log, input_file=path.name,
                                    seed=self._seed, action_sha256=reply["action_sha256"])
            self._observed[frame["env"]["steps"]] = fingerprint(frame)
            self._seed += 1
            return result

    def restage(self, frame, *, side, staging, target, journal):
        with self._exclusive():
            if self.state != "policy" or self._last_op not in ("policy", "verified_fault_prefix") or self._used:
                raise ValueError("restaging requires completed policy receipt and unused intervention")
            self._check(frame)
            self._timely(frame)
            anchor = staging["env"]
            if (not target or boundary(anchor)[:-2] != self._current[:-2]
                    or anchor["steps"] >= frame["env"]["steps"] or staging["timestamp_ns"] >= frame["timestamp_ns"]
                    or fingerprint(staging) != self._observed.get(anchor["steps"])):
                raise ValueError("unknown or stale staging pose")
            actions, rows, selected = plan(frame, side, staging, self.trail)
            if frame["env"]["step_limit"] - frame["env"]["steps"] < rows:
                raise ValueError("insufficient rows for restaging")
            self._used = True
            self._goal = (side, staging, target)
            route_points = None if selected is None else [self.trail[r][side]["end_pose"][:3] for r in selected]
            native_log = SkillJournal(journal, self.worker, side, frame, staging, route_points)
            return self._dispatch("restage", frame, actions, rows, native_log, side=side, target=target,
                                  historical_rows=selected,
                                  anchor_row=anchor["steps"], discarded_policy_rows=True)

    def handback(self, fresh_frame, *, target_visible):
        with self._exclusive():
            if self.state != "await_handback" or self._last_op != "restage":
                raise ValueError("missing completed skill receipt")
            self._check(fresh_frame)
            self._timely(fresh_frame)
            side, staging, target = self._goal
            joints, xyz, opening = arm(fresh_frame, side)
            goal, anchor_xyz, _ = arm(staging, side)
            joint_error = float(np.max(abs(joints - goal)))
            tcp_error = float(np.linalg.norm(xyz - anchor_xyz))
            result = dict(target=target, target_visible=target_visible is True, opening=opening,
                          max_joint_error_rad=joint_error, tcp_error_m=tcp_error,
                          row=fresh_frame["env"]["steps"], physics=fresh_frame["env"]["physics_step"])
            if opening < OPEN or joint_error > JOINT_TOL or tcp_error > TCP_TOL:
                self.state = "unverified_skill"
                self._event("unverified_skill", **result)
                raise ValueError("restaging endpoint did not converge")
            if target_visible is not True:
                self._event("visibility_unknown", **result)
                raise ValueError("target not visible for handback")
            self.state = "policy"
            self._event("handback", observation=fingerprint(fresh_frame), **result)
            return result

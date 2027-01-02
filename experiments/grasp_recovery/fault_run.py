"""One conditional RoboRecover continuation, with witnessed prefix and original native budget."""
import argparse
import csv
import hashlib
import importlib
import io
import json
import multiprocessing
import os
from pathlib import Path
import sys
import time

import numpy as np

from experiments.grasp_recovery import faults, pilot, restaging, score
from experiments.phase2 import robotwin_probe as probe


FIRST = {26: "A", 27: "B", 42: "B", 166: "A"}
TASK_DIGESTS = {"blocks_ranking_rgb": "0e632df38d9024e7952c0df7a1f59e3d011b537724e6e6588455dee4d4e6074b",
                "place_cans_plasticbox": "5d004110de53d95c7a6fc7721f9136d96b9792a61b97686f7b5489ff7ec48a5f"}
TOOLS = {"robotwin_handoff.py": "e099cfee54586a72b0cdb056a3b92fba7057804255ce8ad9b188162670db87db",
         "robotwin_trace_utils.py": "d2179cc10ab8961c13351a83d74514f36b587db809ab23b1d36f32e42fe90602"}


def eligible(cohort):
    return (not cohort["open_attempts"] and cohort["valid_pairs"] == len(pilot.roster())
            and cohort["harms"] == 0 and cohort["rescues"] == 0
            and all(cohort["costs"][arm]["attempts"] == len(pilot.roster()) for arm in "AB"))


def padded_block(actions, start):
    block = actions[start:start + 32]
    if not len(block):
        raise ValueError("empty recorded prefix block")
    return np.pad(block, ((0, 32-len(block)), (0, 0)), mode="edge"), len(block)


class FaultExecutor(restaging.Executor):
    def __init__(self, *args):
        super().__init__(*args)
        if self.state != "policy":
            raise ValueError("fault playback must acquire a fresh native episode")
        self.state = "replaying_fault"

    def recorded(self, frame, actions, rows, journal, sample_id):
        with self._exclusive():
            if self.state != "replaying_fault":
                raise ValueError("recorded prefix does not own this episode")
            native_log = restaging.PolicyJournal(journal, self.worker, self.trail)
            result = self._dispatch("recorded_prefix", frame, actions, rows, native_log,
                                    sample_id=sample_id, action_sha256=probe.digest(actions))
            self._observed[frame["env"]["steps"]] = restaging.fingerprint(frame)
            if self.state != "terminal":
                self.state = "replaying_fault"
            return result


class FaultPrefix:
    executor_type = FaultExecutor

    def __init__(self, root, index):
        self.root = Path(root).resolve(strict=True)
        records = faults.inspect_release(self.root)["records"]
        self.record = next(record for record in records if record["index"] == index)
        raw = faults.verified(self.root / "index.csv", faults.MANIFESTS["index.csv"])
        row = next(r for r in csv.DictReader(io.StringIO(raw.decode()))
                   if r["platform"] == "robotwin" and int(r["index"]) == index)
        self.scenario = json.loads(faults.verified(self.root / row["scenario"], row["scenario_sha256"]))
        self.actions = np.asarray(self.scenario["actions"], np.float64)
        with np.load(io.BytesIO(faults.verified(self.root / row["snapshot"], row["snapshot_sha256"])),
                     allow_pickle=False) as archive:
            self.snapshot = dict(archive)
        hashes = json.loads(faults.verified(self.root / "metadata/snapshot-sha256.json",
                                            faults.MANIFESTS["metadata/snapshot-sha256.json"]))
        self.metadata = json.loads(faults.verified(self.root / row["metadata"], hashes[row["metadata"]]))
        self.spec = dict(pair=f"RR{index:03}", case=f"RR{index:03}", task=self.record["task"],
                         instruction=self.record["instruction"], seed=self.record["seed"], config="demo_clean",
                         step_limit=self.record["native_limit"])
        self.cursor = 0
        self.checked = False

    def live_state(self, worker, *, initial):
        scripts = self.root / "overlays/RoboTwin/script"
        for name, digest in TOOLS.items():
            faults.verified(scripts / name, digest)
        sys.path.insert(0, str(scripts))
        try:
            handoff = importlib.import_module("robotwin_handoff")
            trace = importlib.import_module("robotwin_trace_utils")
        finally:
            sys.path.remove(str(scripts))
        if (Path(handoff.__file__).resolve() != scripts / "robotwin_handoff.py"
                or Path(trace.__file__).resolve() != scripts / "robotwin_trace_utils.py"):
            raise ValueError("wrong source for the pinned snapshot verifier")
        env = worker.env
        entities = [c.entity.name for c in env.scene.physx_system.rigid_dynamic_components]
        if entities != self.metadata["objects"]:
            raise ValueError("dynamic body order differs from published snapshot")
        state = handoff.robotwin_state(env)
        if initial:
            # Use the upstream orientation conventions and require every stated field.
            obs = env.get_obs()
            if not {"left_endpose", "right_endpose", "left_gripper", "right_gripper"} <= set(obs["endpose"]):
                raise ValueError("missing native reset measurements")
            errors = trace.initial_state_error(obs, self.scenario["initial_state"])
            if errors.exceeds_tolerance(joint_tol=0.05, endpose_pos_tol=0.02, endpose_rot_tol=0.15,
                                        gripper_tol=0.05):
                raise ValueError("RoboRecover initial joint or end pose mismatch")
        else:
            joints = [j for art in env.scene.get_all_articulations() for j in art.get_active_joints()]
            state["drives"] = np.asarray([[j.get_drive_target(), j.get_drive_velocity_target()] for j in joints])
            state["grip"] = np.asarray([env.robot.left_gripper_val, env.robot.right_gripper_val])
        return state

    def validate(self, executor, frame, *, initial):
        state = self.live_state(executor.worker, initial=initial)
        label = "reset" if initial else "fork"
        with (executor.folder / f"fault-{label}.npz").open("xb") as stream:
            np.savez_compressed(stream, **state)
        if initial:
            faults.compare_state(state, self.snapshot, initial=True)
            if frame["env"]["episode_id"] != str(self.scenario["episode_idx"]):
                raise ValueError("wrong published episode number")
        else:
            faults.check_checkpoint(frame["env"], state, self.snapshot, index=self.record["index"])

    def advance(self, executor, frame, journal):
        if self.checked:
            return None
        row = frame["env"]["steps"]
        if row != self.cursor:
            raise ValueError("recorded qpos segment was skipped or replayed")
        if row == 0:
            self.validate(executor, frame, initial=True)
        if row == len(self.actions):
            with executor._exclusive():
                if executor.state != "replaying_fault" or executor._last_op != "recorded_prefix":
                    raise ValueError("no verified prefix receipt")
                executor._check(frame)
                self.validate(executor, frame, initial=False)
                if set(executor.trail) != set(range(row+1)) or set(executor._observed) != set(range(0, row, 32)):
                    raise ValueError("incomplete witnessed prefix")
                executor._event("verified_fault_prefix", sample_id=self.record["sample_id"], row=row,
                                physics=frame["env"]["physics_step"], remaining=self.record["remaining"],
                                observation=restaging.fingerprint(frame))
                executor._last_op = "verified_fault_prefix"
                executor.state = "policy"
                self.checked = True
            return None
        actions, rows = padded_block(self.actions, row)
        result = executor.recorded(frame, actions, rows, journal, self.record["sample_id"])
        if result["status"] != "completed" or result["rows"] != rows:
            raise ValueError("published prefix ended before its nonterminal handoff")
        self.cursor += rows
        return result

    def audit_block(self, intent, frame, next_frame):
        start = frame["env"]["steps"]
        if start % 32 or not 0 <= start < len(self.actions):
            raise ValueError("unexpected recorded prefix alignment")
        actions, count = padded_block(self.actions, start)
        digest = probe.digest(actions)
        if (intent["sample_id"] != self.record["sample_id"] or intent["action_sha256"] != digest
                or next_frame["env"]["steps"] != start + count or intent["requested"] != count):
            raise ValueError("recorded prefix log differs from the fixed qpos sequence")
        return dict(action_sha256=digest, actions=actions.tolist())


def make_worker(root, fault):
    from rap.adapters.robotwin.worker import Env

    class ScenarioEnv(Env):
        def _build(self, seed):
            self.episode_num = fault.scenario["episode_idx"]
            super()._build(seed)

    spec = fault.spec
    return ScenarioEnv(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")


def run_child(release, index, arm, folder, checkpoint, cost):
    from importlib.metadata import version
    os.setsid()
    fault = FaultPrefix(release, index)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(pilot.ROOT / "vendor/xr-harness/rap-runtime/src"))
    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    worker = None
    status = "infrastructure_interruption"
    try:
        versions = {name: version(name) for name in ("sapien", "mplib")}
        if versions != {"sapien": "3.0.0b1", "mplib": "0.2.1"}:
            raise ValueError("RoboRecover simulator versions differ")
        faults.verified(root / faults.LIMIT_FILE, faults.LIMIT_DIGEST)
        task_source = f"envs/{fault.spec['task']}.py"
        faults.verified(root / task_source, TASK_DIGESTS[fault.spec["task"]])
        source = [task_source, "envs/_base_task.py", "envs/robot/robot.py",
                  "envs/robot/planner.py", "task_config/demo_clean.yml", faults.LIMIT_FILE]
        probe.write_json(folder / "runtime.json", dict(versions=versions, release=faults.RELEASE,
                         files={s: hashlib.sha256((root/s).read_bytes()).hexdigest() for s in source}))
        worker = make_worker(root, fault)
        worker.env.set_instruction(fault.spec["instruction"])
        with pilot.video(worker, folder):
            status = pilot.episode(worker, fault.spec, arm, folder, checkpoint, cost, fault=fault)
        if not fault.checked and status == "native_terminal":
            status = "prefix_already_terminal"
    except Exception as exc:
        writer = getattr(worker, "_grasp_writer", None)
        cost["error"] = f"{type(exc).__name__}: {exc}"
        if getattr(writer, "state", None) == "unknown_receipt":
            status = "unknown_receipt"
        elif isinstance(exc, TimeoutError):
            status = "timeout"
        elif getattr(writer, "state", None) in ("await_handback", "unverified_skill"):
            status = "unverified_handback"
        elif not fault.checked:
            status = "unverified_fault_prefix"
        raise
    finally:
        end = worker.env_state() if worker is not None else None
        try:
            if worker is not None:
                worker.close()
        finally:
            cost.update(status=status, state=end, end_ns=time.time_ns(), fault_index=index, prefix_verified=fault.checked)
            probe.write_json(folder / "outcome.json", cost)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--full", required=True, type=Path, help="the original eight audited full-task attempts")
    parser.add_argument("--index", choices=list(faults.CASES), required=True, type=int)
    parser.add_argument("--arm", choices=["A", "B"], required=True)
    parser.add_argument("--checkpoint", required=True, type=Path)
    args = parser.parse_args()
    root = args.full.resolve(strict=True)
    full = score.cohort(root)
    if not eligible(full):
        parser.error("conditional cohort is closed by the audited full-task results")
    release = args.release.resolve(strict=True)
    fault = FaultPrefix(release, args.index)
    from experiments.grasp_recovery import fault_score
    completed = fault_score.report(root, release)
    conflicts = {"unknown_receipt", "unverified_handback"}
    if completed["harms"] or any(p.get(a, {}).get("status") in conflicts
                                 for p in completed["pairs"].values() for a in "AB"):
        parser.error("fault cohort paused after harm or unresolved execution")
    folder = root / "fault-continuations" / fault.spec["pair"] / args.arm
    if args.arm != FIRST[args.index]:
        prior = folder.parent / FIRST[args.index] / "outcome.json"
        if not prior.is_file():
            parser.error("the first scheduled arm has no recorded outcome")
    checkpoint = args.checkpoint.resolve(strict=True)
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    cost = dict(start_ns=time.time_ns(), pair=fault.spec["pair"], arm=args.arm, seed=fault.spec["seed"],
                automatic_resets=1, manual_resets=0, policy_requests=0)
    probe.write_json(folder / "attempt.json", dict(**cost, full_pairs=full["valid_pairs"],
                                                  full_net_rescues=full["net_rescues"]))
    child = multiprocessing.get_context("spawn").Process(target=run_child,
                    args=(release, args.index, args.arm, folder, checkpoint, cost))
    child.start()
    cause = pilot.supervise(child, folder)
    if not (folder / "outcome.json").exists():
        try:
            events = score.lines(folder / "executor.jsonl")
            last = next((e["event"] for e in reversed(events)
                         if e["event"] in ("intent", "receipt", "unknown_receipt", "cancelled_before_first_row")), "")
        except (KeyError, ValueError):
            last = "unknown_receipt"
        status = "timeout" if cause == "deadline" else "infrastructure_interruption"
        if (folder / "clock.json").is_file():
            cost["first_observation_ns"] = json.loads((folder / "clock.json").read_text())["first_observation_ns"]
        cost.update(status="unknown_receipt" if last in ("intent", "unknown_receipt") else status,
                    state=None, stop_cause=cause, end_ns=time.time_ns(), fault_index=args.index,
                    policy_requests=len(list(folder.glob("request-*.json"))), error=f"child exit {child.exitcode}")
        probe.write_json(folder / "outcome.json", cost)
    if child.exitcode:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

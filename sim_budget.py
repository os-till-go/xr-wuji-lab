"""Stage the pinned RAP simulator in a fresh, private import directory."""
from pathlib import Path
import importlib.util
import shutil


def patched(source):
    guard = '        if len(path["position"]) > planner.plan_step_lim:'
    if source.count(guard) != 1:
        raise ValueError("review worker revision")
    anchor = '        planner = getattr(robot, arm + "_planner")'
    if source.count(anchor) != 1:
        raise ValueError("review planner selection")
    source = source.replace(anchor, anchor + """
        requested = os.environ.get("ROBOTWIN_PLANNER", "mplib_RRT")
        if requested == "mplib_RRT" and getattr(planner, "planner_type", None) != requested:
            planner = getattr(robot, arm + "_mplib_planner", None)
        actual = type(planner).__name__
        print(f"RAP planner requested={requested} actual={actual}", file=sys.stderr, flush=True)
        if requested == "mplib_RRT":
            if actual != "MplibPlanner" or planner.planner_type != requested:
                raise ValueError("requested mplib_RRT unavailable")
        elif requested != "curobo" or actual != "CuroboPlanner":
            raise ValueError("requested planner unavailable")""")
    # Bind the declarations only to this native getter and planner convention.
    for part in ('f"get_{arm}_tcp_pose"', 'return [x, y, z, qx, qy, qz, qw]',
                 'world(pose) * world(self.ee_pose(arm)).inv()', 'frame = time.time_ns(), observation, {}'):
        if source.count(part) != 1:
            raise ValueError("review native TCP and snapshot clock")
    original = 'arms={arm: self.state(arm)["arm"] for arm in arms})'
    if source.count(original) != 1:
        raise ValueError("review arm snapshot")
    source = source.replace(original, '''arms={arm: dict(self.state(arm)["arm"], episode_id=str(self.episode_num),
                                    simulation_step=self.steps) for arm in arms})''')
    # XR decision_feedback consumes per-arm arrival flags in the action receipt.
    # Derive them from the native convergence checks, without asserting grasp.
    start = source.index("    def _feedback(self, targets):")
    end = source.index("    def plan(", start)
    feedback = source[start:end]
    for before, after in (
        ('        feedback, residuals = {}, {}',
         '        feedback, residuals = {}, {}\n        arm_checks, gripper_checks = {}, {}'),
        ('            state = feedback[arm] = self.state(arm)["arm"]',
         '            state = feedback[arm] = dict(self.state(arm)["arm"])'),
        ('            err = residuals[arm] = {}',
         '            err = residuals.setdefault(arm, {})'),
        ('                reached &= p <= POSITION_TOLERANCE_M and r <= ORIENTATION_TOLERANCE_RAD',
         '                check = p <= POSITION_TOLERANCE_M and r <= ORIENTATION_TOLERANCE_RAD\n'
         '                arm_checks.setdefault(arm, []).append(bool(check))\n'
         '                reached &= check'),
        ('                reached &= e <= JOINT_TOLERANCE_RAD',
         '                check = e <= JOINT_TOLERANCE_RAD\n'
         '                arm_checks.setdefault(arm, []).append(bool(check))\n'
         '                reached &= check'),
        ('                reached &= e <= GRIPPER_TOLERANCE',
         '                check = e <= GRIPPER_TOLERANCE\n'
         '                gripper_checks.setdefault(arm, []).append(bool(check))\n'
         '                reached &= check'),
        ('        return dict(feedback=feedback, errors=residuals, target_reached=reached)',
         '''        for arm, state in feedback.items():
            state.update(residuals[arm])
            if arm in arm_checks:
                state["arm_reached"] = all(arm_checks[arm])
            if arm in gripper_checks:
                state["gripper_reached"] = all(gripper_checks[arm])
            checks = arm_checks.get(arm, []) + gripper_checks.get(arm, [])
            if checks:
                state["reached"] = all(checks)
        return dict(feedback=feedback, errors=residuals, target_reached=bool(reached))'''),
    ):
        if feedback.count(before) != 1:
            raise ValueError("review native convergence feedback")
        feedback = feedback.replace(before, after)
    source = source[:start] + feedback + source[end:]
    return source.replace(guard, '''        limit = getattr(planner, "plan_step_lim", None)
        if limit is None and type(planner).__name__ == "CuroboPlanner":
            limit = 2500  # local simulation ceiling, 10 seconds at 250 Hz
        if type(limit) is not int or limit <= 0:
            raise ValueError("unknown planner path budget")
        if not 0 < len(path["position"]) <= limit:''')


def _stage_tcp(folder):
    """Expose the pinned native TCP on the existing end_pose wire contract."""
    adapter = folder / 'adapter.py'
    code = adapter.read_text(encoding="utf8")
    anchor = '        self.capabilities = capability_list(self.joint_names)'
    clock = 'clock_id="robotwin:unix"'
    if code.count(anchor) != 1 or code.count(clock) != 1:
        raise ValueError("review adapter TCP declarations")
    # Runtime aggregate and environment samples use the same host time.time_ns().
    # Keep the original source timestamps, ordering and skew checks.
    code = code.replace(clock, 'clock_id="runtime:unix"')
    code = code.replace(anchor, anchor + '''
        for cap in self.capabilities:
            if cap.instance_id not in ARMS:
                continue
            if cap.capability == "state":
                cap.semantics.update(dict(position_unit="m", joint_unit="rad", angle_unit="rad",
                                          pose_format="xyz_xyzw", tool_reference="grasp_center"))
            elif cap.capability == "move_eef":
                cap.semantics.update(dict(tool_reference="grasp_center"))''')
    compile(code, str(adapter), "exec")
    adapter.write_text(code, encoding="utf8")


def stage(package: Path, source_root: Path):
    dest = source_root / "rap"
    worker = Path("adapters/robotwin/worker.py")
    code = patched((package / worker).read_text(encoding="utf-8"))
    compile(code, str(worker), "exec")
    shutil.copytree(package, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (dest / worker).write_text(code, encoding="utf-8")
    _stage_tcp((dest / worker).parent)
    # XR's default observation also polls environment.recording_frame without
    # options. A status reply uses this runtime's time.time_ns(), not a capture.
    training = dest / "training_source.py"
    code = training.read_text(encoding="utf8")
    clock = 'clock_id="simulator:unix"'
    for anchor in (clock, 'stamp = int(value.get("frame", {}).get("timestamp_unix_ns") or time.time_ns())',
                   'timestamp_source="capture" if "frame" in value else "computed"'):
        if code.count(anchor) != 1:
            raise ValueError("review simulation recording clocks")
    code = code.replace(clock, 'clock_id="simulator:unix" if "frame" in value else "runtime:unix"')
    compile(code, str(training), "exec")
    training.write_text(code, encoding="utf8")
    return source_root


def private_adapter(package, source_root):
    """The pinned adapter locates its worker package relative to its own file."""
    root = stage(package, source_root)
    source = root / "rap/adapters/robotwin/adapter.py"
    spec = importlib.util.spec_from_file_location("rap.adapters.robotwin._bounded", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.RobotwinAdapter


def monitor(source_root, window, *, episode_s=1200, require_platform=False):
    """Instrument only the private server tree created by stage()."""
    if type(window) is not int or not 1 <= window < 300:
        raise ValueError("expected a motion window below the worker socket timeout")
    if type(episode_s) is not int or episode_s < 1 or type(require_platform) is not bool:
        raise ValueError("invalid simulation episode settings")
    folder = source_root / "rap/adapters/robotwin"
    shutil.copyfile(Path(__file__).with_name("sim_watch.py"), folder / "sim_watch.py")

    def edit(filename, replacements):
        path = folder / filename
        source = path.read_text(encoding="utf8")
        for anchor, replacement in replacements:
            if source.count(anchor) != 1:
                raise ValueError(f"review {filename} instrumentation: {anchor}")
            source = source.replace(anchor, replacement)
        compile(source, str(path), "exec")
        path.write_text(source, encoding="utf8")

    # Explicit RAP Stop, including when idle. Ordinary per-action error cleanup
    # calls _stop_backend directly and must still allow replanning after an IK miss.
    anchor = "        # Keep the resource reserved until this stop has checked the cleanup result."
    edit("../../runtime.py", [
        # _close() also calls stop(). Identify the caller explicitly since a
        # remote request can supply exactly the same reason during shutdown.
        ("    async def stop(self, scope, reason):",
         "    async def stop(self, scope, reason, *, _local_close=False):"),
        ('steps.append(lambda: self.stop("robot", "runtime stopping"))',
         'steps.append(lambda: self.stop("robot", "runtime stopping", _local_close=True))'),
        (anchor, """        gate = getattr(self.motion, "lab_gate", None)
        if gate is not None and _local_close:
            gate.runtime_close()
        elif gate is not None:
            gate.stop()
""" + anchor),
    ])
    # Keep the actual RAP outcome before the platform reduces it to an empty
    # ControlResponse.stopped. This is local evidence only, not gateway release.
    anchor = "                self.release(status.operation_id)\n        task = asyncio.create_task(perform())"
    edit("../../io.py", [
        (anchor, '''                self.release(status.operation_id)
                if len(first.targets) == 1 and first.targets[0].capability == "stop":
                    gate = getattr(self.runtime.motion, "lab_gate", None)
                    if gate is not None:
                        reason = dictionary(first.targets[0].values).get("reason")
                        gate.record_stop(status, reason)
        task = asyncio.create_task(perform())'''),
    ])
    # Do not probe during reset: the RAP listener is not bound yet.
    anchor = "        if debug_console:\n            for device in runtime.io.devices:"
    edit("../../server.py", [
        (anchor, """        runtime.motion.lab_gate.listening()
""" + anchor),
    ])
    edit("adapter.py", [
        ("        self.worker = worker", f"""        self.worker = worker
        from .sim_watch import Gate
        self.lab_gate = Gate(Path(__file__).resolve().parents[4], {window}, {episode_s}, {require_platform})
        self.lab_gate.check_start(worker)"""),
        ('''            self.worker.call("stop")
        except Exception:
            pass''', '''            self.worker.call("stop")
        except Exception:
            self.lab_gate.stop()
            raise'''),
        ('result = self.worker.call("execute", targets=targets)',
         'result = self.lab_gate.execute(self.worker, targets, context)'),
        ('        if task and task != self.task:',
         '        if hasattr(self, "lab_gate"):\n            raise ValueError("single simulation episode; reset disabled")\n        if task and task != self.task:'),
    ])
    edit("worker.py", [
        ('                    result = env.execute(params["targets"])',
         '                    from .sim_watch import run_worker\n                    result = run_worker(env, params)'),
        ('        for i in range(budget):', '''        for i in range(budget):
            self.lab_trace.checkpoint(self.steps)'''),
        ('        env.take_action_cnt += 1', '''        self.lab_trace.checkpoint(self.steps)
        self.lab_trace.emit("plan", step=self.steps, planned=count,
                            settle=settle, budget=budget, wait=wait)
        env.take_action_cnt += 1'''),
        ('            self.steps += 1', '''            self.steps += 1
            self.lab_trace.tick(self.steps)'''),
        ('                if self._feedback(targets)["target_reached"]:', '''                reached = self._feedback(targets)["target_reached"]
                self.lab_trace.emit("feedback", step=self.steps, reached=bool(reached))
                if reached:'''),
    ])

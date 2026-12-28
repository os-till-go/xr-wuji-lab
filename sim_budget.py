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
    return source.replace(guard, '''        limit = getattr(planner, "plan_step_lim", None)
        if limit is None and type(planner).__name__ == "CuroboPlanner":
            limit = 2500  # local simulation ceiling, 10 seconds at 250 Hz
        if type(limit) is not int or limit <= 0:
            raise ValueError("unknown planner path budget")
        if not 0 < len(path["position"]) <= limit:''')


def stage(package: Path, source_root: Path):
    dest = source_root / "rap"
    worker = Path("adapters/robotwin/worker.py")
    code = patched((package / worker).read_text(encoding="utf-8"))
    compile(code, str(worker), "exec")
    shutil.copytree(package, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (dest / worker).write_text(code, encoding="utf-8")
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
        (anchor, """        gate = getattr(self.motion, "lab_gate", None)
        if gate is not None:
            gate.stop()
""" + anchor),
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

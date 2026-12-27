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

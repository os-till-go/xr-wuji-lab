from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from sim_budget import patched, stage


class CuroboPlanner:
    pass


class TestBudget(unittest.TestCase):
    def setUp(self):
        self.rap = Path(__file__).resolve().parents[1] / "vendor/xr-harness/rap-runtime/src/rap"
        self.worker = Path("adapters/robotwin/worker.py")
        self.source = (self.rap / self.worker).read_text(encoding="utf-8")
        updated = patched(self.source)
        block = updated[updated.index('        limit = getattr(planner,'):updated.index('        return path["position"]')]
        namespace = {}
        exec("def check(planner, path, arm='right'):\n" + block, namespace)
        self.check = namespace["check"]

    def test_native_budget(self):
        for limit in (1, 25, 2500):
            planner = SimpleNamespace(plan_step_lim=limit)
            self.check(planner, dict(position=range(limit)))
            with self.assertRaises(ValueError):
                self.check(planner, dict(position=range(limit+1)))

    def test_missing_attribute(self):
        self.check(CuroboPlanner(), dict(position=range(2500)))
        for count in (0,2501):
            with self.assertRaises(ValueError):
                self.check(CuroboPlanner(),dict(position=range(count)))
        with self.assertRaises(ValueError):
            self.check(object(),dict(position=[1]))

    def test_invalid_native_limits(self):
        for limit in (True, -1, 0, 2.5):
            with self.assertRaises(ValueError):
                self.check(SimpleNamespace(plan_step_lim=limit),dict(position=[1]))

    def test_backend_selection(self):
        from unittest.mock import patch
        import os
        import sys
        code = patched(self.source)
        start = code.index('        planner = getattr(robot, arm + "_planner")')
        stop = code.index('        entity = getattr(robot, arm + "_entity")', start)
        namespace = dict(os=os, sys=sys)
        exec("def choose(robot, arm='right'):\n" + code[start:stop] + "        return planner", namespace)
        native = type("MplibPlanner", (), {"planner_type": "mplib_RRT"})()
        robot = SimpleNamespace(right_planner=CuroboPlanner(), right_mplib_planner=native)
        with patch.dict(os.environ, ROBOTWIN_PLANNER="mplib_RRT"):
            self.assertIs(namespace["choose"](robot), native)
            del robot.right_mplib_planner
            with self.assertRaises(ValueError):
                namespace["choose"](robot)
        with patch.dict(os.environ, ROBOTWIN_PLANNER="curobo"):
            self.assertIs(namespace["choose"](robot), robot.right_planner)
            robot.right_planner = native
            with self.assertRaises(ValueError):
                namespace["choose"](robot)

    def test_private_tree(self):
        with TemporaryDirectory() as tmp:
            dest = stage(self.rap, Path(tmp)/"import")
            self.assertEqual((dest/"rap"/self.worker).read_text(encoding="utf-8"), patched(self.source))
            self.assertEqual((self.rap/self.worker).read_text(encoding="utf-8"), self.source)
            with self.assertRaises(FileExistsError):
                stage(self.rap, dest)
            with self.assertRaises(ValueError):
                patched(patched(self.source))

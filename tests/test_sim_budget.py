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

    def test_private_tree(self):
        with TemporaryDirectory() as tmp:
            dest = stage(self.rap, Path(tmp)/"import")
            self.assertEqual((dest/"rap"/self.worker).read_text(encoding="utf-8"), patched(self.source))
            self.assertEqual((self.rap/self.worker).read_text(encoding="utf-8"), self.source)
            with self.assertRaises(FileExistsError):
                stage(self.rap, dest)
            with self.assertRaises(ValueError):
                patched(patched(self.source))

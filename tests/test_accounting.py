import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import sim_watch
from sim_watch import Trace, run_worker, status


class TestMotionAccounting(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        module = self.folder / "runtime/rap/adapters/robotwin/sim_watch.py"
        filename = patch.object(sim_watch, "__file__", str(module))
        filename.start()
        self.addCleanup(filename.stop)
        self.env = SimpleNamespace(steps=0, env=SimpleNamespace(take_action_cnt=0),
                                   env_state=lambda: dict(done=False))
        self.params = {"targets": [], "lab_action": "ik"}

    def test_known_ik_rejection(self):
        self.env.execute = Mock(side_effect=ValueError("IK failed"))
        self.assertEqual(run_worker(self.env, self.params), {"lab_rejected": "IK failed"})

    def test_partial_action_is_not_an_ik_rejection(self):
        def partial(targets):
            self.env.env.take_action_cnt += 1
            raise ValueError("interrupted")
        self.env.execute = partial
        with self.assertRaises(ValueError):
            run_worker(self.env, self.params)

    def test_pending_and_late_judgment(self):
        trace = Trace(self.folder, "test")
        with patch("time.time_ns", return_value=0):
            trace.emit("dispatch", request_id="test", window_s=1)
        self.assertTrue(status(self.folder)["window_exceeded"])
        self.assertIsNone(status(self.folder)["judgment"])
        trace.emit("judgment", step=513, success=True, done=True)
        trace.emit("locked", cause="late_reply")
        self.assertTrue(status(self.folder)["judgment"]["success"])
        trace = Trace(self.folder, "another")
        trace.emit("dispatch", request_id="new", window_s=1)
        self.assertIsNone(status(self.folder)["judgment"])

    def test_preflight_order_and_matching_starts(self):
        import lab
        def run(cmd, **kwargs):
            if cmd[-1] != "check":
                folder = Path(cmd[cmd.index("--out")+1])
                folder.mkdir()
                (folder / "diagnosis.json").write_text('{"passed":true}')
                (folder / "reset.json").write_text('{"arms":{}, "reset_camera_rgb_sha256":{}}')
        args = SimpleNamespace(device="cpu", planner="mplib_RRT")
        spec = dict(case="B01", instruction="test")
        with patch("lab.subprocess.run", side_effect=run) as proc, patch("socket.socket"):
            lab.prepare_sim(args, spec, self.folder)
        self.assertEqual([c.args[0][2] for c in proc.call_args_list], ["check", "joint", "lift"])
        self.assertEqual(json.loads((self.folder / "reference.json").read_text())["case"], "B01")

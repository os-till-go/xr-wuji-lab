"""Exercise final-frame attribution and keep native replies on visual failure."""
import base64
import hashlib
import importlib.util
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import lab
from sim_budget import stage
import sim_watch


class RecordingClock(unittest.IsolatedAsyncioTestCase):
    async def test_status_and_capture(self):
        from rap.protocol import rap_pb2 as pb

        with TemporaryDirectory() as tmp:
            root = stage(lab.RAP / "rap", Path(tmp) / "runtime")
            spec = importlib.util.spec_from_file_location("rap._test_training", root / "rap/training_source.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            source = Mock(return_value={"active": False})
            bindings = []
            module.install(SimpleNamespace(runtime=SimpleNamespace(motion=SimpleNamespace(training_read=source)),
                                           devices=[SimpleNamespace(instance_id="environment")], add=bindings.append))
            request = pb.ReadRequest(targets=[pb.TargetRef(instance_id="environment", capability="recording_frame")])
            status, = (await anext(bindings[0].read(request))).samples
            self.assertEqual((status.timestamp_source, status.clock_id), ("computed", "runtime:unix"))
            self.assertGreater(status.timestamp_unix_ns, 0)
            source.return_value = {"frame": {"timestamp_unix_ns": "1798529039729653836"}}
            capture, = (await anext(bindings[0].read(request))).samples
            self.assertEqual((capture.timestamp_source, capture.clock_id), ("capture", "simulator:unix"))
            self.assertEqual(capture.timestamp_unix_ns, 1798529039729653836)


class TerminalRecording(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        path = self.folder / "runtime/rap/adapters/robotwin/sim_watch.py"
        module = patch.object(sim_watch, "__file__", str(path))
        module.start()
        self.addCleanup(module.stop)
        self.params = dict(lab_action="one", targets=[])
        stream = BytesIO()
        Image.new("RGB", (4, 3), "red").save(stream, "PNG")
        payload = base64.b64encode(stream.getvalue()).decode()
        self.snapshot = dict(timestamp_unix_ns=1_800_000_000_000_000_001,
                             arms={s: dict(episode_id="17", simulation_step=974) for s in ("left", "right")},
                             cameras={c + "_camera": dict(rgb=payload) for c in ("head", "left", "right")})
        self.result = dict(episode_id="17", executed_steps=974, completion="target_reached", target_reached=True)
        self.state = dict(episode_id="17", physics_step=974, done=False, success=False)
        self.env = SimpleNamespace(steps=0, env=SimpleNamespace(take_action_cnt=0),
                                   env_state=lambda: self.state, snapshot=Mock(return_value=self.snapshot))

        def execute(targets):
            self.env.steps = 974
            return self.result.copy()

        self.env.execute = Mock(side_effect=execute)

    def test_three_views_from_one_snapshot(self):
        result = sim_watch.run_worker(self.env, self.params)
        recording = result.pop("recording")
        self.assertEqual(result, self.result)
        self.env.snapshot.assert_called_once()
        self.assertEqual(recording["action_id"], "one")
        self.assertEqual(recording["episode_id"], "17")
        self.assertEqual(recording["status"], "saved")
        self.assertEqual({f["camera"] for f in recording["files"]},
                         {"camera.front", "camera.left_wrist", "camera.right_wrist"})
        for frame in recording["keyframes"]:
            self.assertEqual(frame["physics_step"], 974)
            self.assertEqual(frame["timestamp_unix_ns"], str(self.snapshot["timestamp_unix_ns"]))
            data = Path(frame["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), frame["sha256"])

    def unavailable(self):
        result = sim_watch.run_worker(self.env, self.params)
        recording = result.pop("recording")
        self.assertEqual(result, self.result)
        self.assertEqual(recording["status"], "unavailable")
        self.assertNotIn("keyframes", recording)
        self.env.execute.assert_called_once()
        self.assertFalse((self.folder / "terminal-frames").exists())
        self.assertFalse(sim_watch.status(self.folder)["judgment"]["success"])

    def test_other_episode(self):
        self.snapshot["arms"]["left"]["episode_id"] = "18"
        self.unavailable()

    def test_stale_step(self):
        self.snapshot["arms"]["right"]["simulation_step"] -= 1
        self.unavailable()

    def test_partial_capture(self):
        self.snapshot["cameras"].pop("head_camera")
        self.unavailable()

    def test_broken_png(self):
        self.snapshot["cameras"]["right_camera"]["rgb"] = base64.b64encode(b"\x89PNG").decode()
        self.unavailable()

    def test_stopped_action_does_not_render(self):
        execute = self.env.execute.side_effect

        def stop_after_motion(targets):
            result = execute(targets)
            sim_watch.request_stop(self.folder)
            return result

        self.env.execute.side_effect = stop_after_motion
        self.unavailable()
        self.env.snapshot.assert_not_called()

    def test_preserve_existing_recording(self):
        self.result["recording"] = {"status": "saved", "recording_id": "existing"}
        self.assertEqual(sim_watch.run_worker(self.env, self.params), self.result)
        self.env.snapshot.assert_not_called()


class DefaultObservation(unittest.TestCase):
    def setUp(self):
        from verify_xr_pipeline import TARGETS

        self.samples = []
        for key in sorted(TARGETS):
            name, capability = key.rsplit(".", 1)
            values = dict(episode_id="0", simulation_step=347, physics_step=347, end_pose=[0.] * 7)
            self.samples.append(dict(target=dict(instance_id=name, capability=capability),
                                     clock_id="runtime:unix", timestamp_unix_ns="1",
                                     timestamp_source="computed", values=values))

    def test_cached_arm_after_lift(self):
        from verify_xr_pipeline import observation

        self.assertEqual(observation(self.samples, 347)["step"], 347)
        arm = next(s for s in self.samples if s["target"]["instance_id"] == "arm.right")
        arm["values"]["simulation_step"] = 0
        with self.assertRaisesRegex(ValueError, "stale arm.right"):
            observation(self.samples, 347)

    def test_default_status_clock(self):
        from verify_xr_pipeline import observation

        status = next(s for s in self.samples if s["target"]["capability"] == "recording_frame")
        status["clock_id"] = "simulator:unix"
        with self.assertRaisesRegex(ValueError, "clocks"):
            observation(self.samples, 347)
        self.samples.remove(status)
        with self.assertRaisesRegex(ValueError, "targets"):
            observation(self.samples, 347)

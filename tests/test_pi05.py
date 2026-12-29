"""Pure CPU tests for the private RoboTwin policy path."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np

import cases
from experiments.phase2 import pi05_policy as policy
from experiments.phase2 import robotwin_probe as probe


class Inputs(unittest.TestCase):
    def setUp(self):
        self.raw = dict(left_arm=[1.] * 6, right_arm=[2.] * 6, left_gripper=0.2,
                        right_gripper=0.8, vector=[1.] * 6 + [0.2] + [2.] * 6 + [0.8])
        self.rgb = {key: {"rgb": np.full((240, 320, 3), i, np.uint8)}
                    for i, key in enumerate(probe.CAMERAS)}
        self.obs = dict(joint_action=self.raw, observation=self.rgb)

    def test_semantic_routing_and_file_roundtrip(self):
        frame = probe.policy_frame(self.obs)
        np.testing.assert_array_equal(frame["state"], self.raw["vector"])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "frame-0.npz"
            np.savez(path, **frame)
            hashes = {role: probe.digest(self.rgb[key]["rgb"]) for key, role in probe.CAMERAS.items()}
            probe.write_json(path.with_suffix(".json"), dict(native=self.raw["vector"], rgb=hashes))
            got = policy.observation(path, "pick up the blue block")
            self.assertEqual(got["prompt"], "pick up the blue block")
            for i, name in enumerate(("cam_high", "cam_left_wrist", "cam_right_wrist")):
                self.assertEqual(got["images"][name].shape, (3, 240, 320))
                self.assertTrue((got["images"][name] == i).all())
            frame["cam_right_wrist"] = frame["cam_left_wrist"]
            np.savez(path, **frame)
            with self.assertRaisesRegex(ValueError, "cam_right_wrist"):
                policy.observation(path, "test")

    def test_reject_bad_gripper_or_swapped_state(self):
        for value in (0.8, -1., float("nan")):
            self.raw["vector"][6] = value
            with self.assertRaises(ValueError):
                probe.policy_frame(self.obs)
        self.raw["vector"][6] = self.raw["left_gripper"] = 1.1
        with self.assertRaises(ValueError):
            probe.policy_frame(self.obs)

    def test_reset_identity(self):
        spec = cases.select("B01")
        state = dict(spec, steps=0, physics_step=0, done=False)
        arms = {k: dict(joints_pos=[0.] * 6, gripper=0.98, end_pose=[0.] * 7) for k in probe.SIDES}
        ref = dict(spec, arms=arms, reset_camera_rgb_sha256={"head": "one"})
        record = dict(env=state, rgb={"head": "one"}, measured=arms)
        probe.verify_reset(spec, ref, record)
        for change in [dict(rgb={"head": "two"}), dict(env=dict(state, physics_step=4)),
                       dict(measured=dict(arms, left=dict(arms["left"], gripper=1.)))]:
            with self.assertRaises(ValueError):
                probe.verify_reset(spec, ref, dict(record, **change))

    def test_checksum(self):
        with TemporaryDirectory() as tmp:
            wrong = Path(tmp) / "norm_stats.json"
            wrong.write_text("{}")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                policy.verify_file(wrong, policy.NORM)


class NativeActions(unittest.TestCase):
    def setUp(self):
        self.rows = 0
        self.success = False
        self.steps = 0
        self.scene = SimpleNamespace(step=lambda: None)
        self.env = SimpleNamespace(scene=self.scene, take_action=self.take_action, check_success=lambda: False)
        self.journal = io.StringIO()
        self.actions = np.ones((32, 14))

    def env_state(self):
        return dict(physics_step=self.steps, steps=self.rows, success=self.success, done=self.success)

    def observation(self):
        return {}

    def take_action(self, action, action_type):
        self.assertEqual(action_type, "qpos")
        self.rows += 1
        for _ in range(3):
            self.env.scene.step()
            self.success = self.env.check_success()
            if self.success:
                break

    def run_probe(self, stop=lambda: False):
        probe.execute_chunk(self, self.actions, 32, stop, self.journal)
        self.assertIs(self.env.scene, self.scene)

    def test_stop_between_rows(self):
        self.run_probe(lambda: self.rows >= 2)
        self.assertEqual((self.rows, self.steps), (2, 6))
        log = [json.loads(line) for line in self.journal.getvalue().splitlines()]
        self.assertEqual(log[-1]["checks"], [[4, False], [5, False], [6, False]])
        self.run_probe(lambda: True)
        self.assertEqual(self.steps, 6)

    def test_success_on_first_tick_of_second_row(self):
        self.env.check_success = lambda: self.steps == 4
        self.run_probe()
        self.assertEqual((self.rows, self.steps), (2, 4))
        self.run_probe()
        self.assertEqual(self.steps, 4)

    def test_no_silent_padding_or_partial_dispatch(self):
        for shape in [(32, 32), (25, 54), (32, 13), (31, 14)]:
            self.actions = np.zeros(shape)
            with self.assertRaises(ValueError):
                self.run_probe()
        self.actions = np.ones((32, 14))
        self.actions[-1, -1] = np.nan
        with self.assertRaises(ValueError):
            self.run_probe()
        self.assertEqual(self.rows, 0)

    def test_fail_on_missing_judge(self):
        self.env.take_action = lambda action, action_type: self.env.scene.step()
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            self.run_probe()
        self.assertEqual(self.steps, 1)
        self.assertIs(self.scene, self.env.scene)

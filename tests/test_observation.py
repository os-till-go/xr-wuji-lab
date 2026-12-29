"""Offline XR lift preview and combined-read fixtures. No RAP server or writes."""
from io import BytesIO
from types import SimpleNamespace
import unittest

from google.protobuf.struct_pb2 import Struct
from PIL import Image

from xr_tcp import check_lift_preview, inspect_observation


class Observation(unittest.TestCase):
    def setUp(self):
        self.arms = {s: dict(gripper=.4, episode_id="0", simulation_step=974)
                     for s in ("left", "right")}
        self.now = 1_800_000_000_000_000_000
        self.clock = "runtime:unix"
        self.members = [dict(target=dict(instance_id="arm." + side), values=state,
                             clock_id=self.clock, timestamp_unix_ns=str(self.now))
                        for side, state in self.arms.items()]

        def sample(name, capability, data=b""):
            return SimpleNamespace(target=SimpleNamespace(instance_id=name, capability=capability),
                                   clock_id=self.clock, timestamp_unix_ns=self.now, data=data)

        self.robot = sample("robot", "state")
        self.frame = SimpleNamespace(samples=[self.robot], skew_ms=0.)
        for side in ("front", "left_wrist", "right_wrist"):
            image = BytesIO()
            Image.new("RGB", (4, 3), "blue").save(image, "PNG")
            self.frame.samples.append(sample("camera." + side, "rgb", image.getvalue()))

    def inspect(self):
        self.robot.values = Struct()
        self.robot.values.update(dict(members=self.members))
        return inspect_observation(self.frame, self.arms)

    def test_png_header_without_pixels(self):
        self.frame.samples[2].data = b"\x89PNG"
        with self.assertRaisesRegex(ValueError, "left_wrist"):
            self.inspect()

    def test_no_recorded_pixels(self):
        self.frame.samples[1].data = b""
        with self.assertRaisesRegex(ValueError, "front"):
            self.inspect()

    def test_combined_clock_boundary(self):
        self.members[0]["timestamp_unix_ns"] = str(self.now - 100_000_000)
        self.assertEqual(self.inspect()["skew_ms"], 100)
        self.members[0]["timestamp_unix_ns"] = str(self.now - 100_000_001)
        with self.assertRaisesRegex(ValueError, "skew"):
            self.inspect()

    def test_reported_skew_independent_of_sample_stamps(self):
        for skew in (float("nan"), -1, 100.001):
            with self.subTest(skew=skew), self.assertRaisesRegex(ValueError, "skew"):
                self.frame.skew_ms = skew
                self.inspect()

    def test_mixed_clock_identifies_member(self):
        self.members[1]["clock_id"] = "robotwin:unix"
        with self.assertRaisesRegex(ValueError, "arm.right"):
            self.inspect()

    def test_camera_timing_and_pixels(self):
        self.frame.samples[-1].timestamp_unix_ns += 12_540_000
        result = self.inspect()
        self.assertEqual(result["skew_ms"], 12.54)
        self.assertEqual(result["cameras"], 3)
        self.assertEqual(result["views"]["camera.right_wrist"]["size"], [4, 3])
        self.assertEqual(result["views"]["camera.right_wrist"]["offset_ms"], 12.54)

    def test_duplicate_camera_or_arm(self):
        self.frame.samples.append(self.frame.samples[-1])
        with self.assertRaises(ValueError):
            self.inspect()
        self.frame.samples.pop()
        self.members.append(self.members[0])
        with self.assertRaises(ValueError):
            self.inspect()

    def test_lift_preview_does_not_silently_drop_tolerance(self):
        pose = [0., 0., .31, 0., 0., 0., 1.]
        action = dict(target_pose=pose, completion="target_reached")
        target = dict(instance_id="arm.left", capability="move_eef", action=action)
        check_lift_preview(target, "0", "arm.left", "0", pose)
        action["position_tolerance_m"] = .001
        with self.assertRaisesRegex(ValueError, "position_tolerance_m"):
            check_lift_preview(target, "0", "arm.left", "0", pose)
        self.assertEqual(action["position_tolerance_m"], .001)

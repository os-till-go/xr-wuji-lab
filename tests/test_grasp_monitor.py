"""Target identity and consecutive observation requirements for the pilot monitor."""
import unittest

import numpy as np

from experiments.grasp_recovery.monitor import Monitor, MAX_AGE_NS
from experiments.grasp_recovery.vision import CanIdentity, VIEWS, visible


def scene(blue_x=70, hand_x=None, pinch=False, noise=False):
    images = {name: np.full((240, 320, 3), 115, np.uint8) for name in VIEWS}
    if blue_x is not None:
        images["head"][140:156, blue_x:blue_x + 16] = (10, 10, 170)
    if hand_x is not None:
        images["head"][100:153, hand_x:hand_x + 10] = 15
    if noise:
        images["head"][139, 77] = 4
    if pinch:
        images["left_wrist"][175:211, 144:179] = (0, 0, 190)
    return images


def observation(row, images, opening, height, command=None, **kwargs):
    values = dict(row=row, captured_ns=row + 1, now_ns=row + 1, images=images, block_end=True,
                  receipt="complete", commands={"left": opening if command is None else command, "right": 1},
                  measured={"left": {"gripper": opening, "end_pose": [-0.1, 0.05, height, 0, 0, 0, 1]},
                            "right": {"gripper": 1, "end_pose": [0.25, 0, 0.92, 0, 0, 0, 1]}})
    return dict(values, **kwargs)


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.monitor = Monitor("blocks_ranking_rgb")
        self.monitor.observe(**observation(0, scene(), 1, 0.93))
        self.monitor.observe(**observation(32, scene(hand_x=58), 1, 0.82))
        self.monitor.observe(**observation(64, scene(hand_x=58), 0.5, 0.77))

    def close(self, row, **options):
        return self.monitor.observe(**observation(row, scene(hand_x=180, **options), 0.02, 0.84))

    def test_consecutive_stationary_object_and_measured_retreat(self):
        for row in (96, 128):
            self.assertFalse(self.close(row)["eligible"])
        decision = self.close(160, noise=True)
        self.assertEqual((decision["state"], decision["side"], decision["target"], decision["anchor_row"]),
                         ("persistent", "left", "blue", 32))
        self.assertGreater(decision["evidence"]["head_separation_px"], 19)

    def test_reopen_breaks_stall_even_with_stationary_target(self):
        self.close(96)
        self.close(128)
        event = self.monitor.observe(**observation(160, scene(hand_x=65), 0.95, 0.81))
        self.assertEqual(event["state"], "self_recovery")
        self.assertFalse(self.close(192)["eligible"])

    def test_occlusion_motion_contradictory_hold_and_missing_wrist(self):
        self.close(96)
        self.close(128)
        self.assertEqual(self.close(160, pinch=True)["state"], "unknown")
        self.assertFalse(self.close(192)["eligible"])
        self.assertEqual(self.close(224, blue_x=150)["reason"], "target_moved_or_held")
        self.assertFalse(self.close(256, blue_x=None)["eligible"])
        event = observation(288, scene(), 0, 0.85)
        del event["images"]["right_wrist"]
        self.assertEqual(self.monitor.observe(**event)["reason"], "missing_rgb")

    def test_both_arms_active_blocks_one_handed_restage(self):
        self.close(96)
        self.close(128)
        event = observation(160, scene(hand_x=180), 0.01, 0.85)
        event["commands"]["right"] = 0
        self.assertEqual(self.monitor.observe(**event)["reason"], "other_hand_active")

    def test_uncertain_receipt_latches_stop(self):
        self.monitor.observe(**observation(96, scene(), 0, 0.85, receipt="unknown"))
        self.assertEqual(self.close(128)["reason"], "receipt_unconfirmed_dispatch_locked")

    def test_stale_duplicate_and_partial_block_never_add_evidence(self):
        self.close(96)
        for options in (dict(now_ns=129 + MAX_AGE_NS + 1), dict(block_end=False)):
            self.assertFalse(self.monitor.observe(**observation(128, scene(), 0, 0.85, **options))["eligible"])
        self.assertFalse(self.close(128)["eligible"])
        self.assertFalse(self.close(128)["eligible"])

    def test_visibility_requires_exact_fresh_observation_and_skipped_block_clears_state(self):
        self.close(96)
        self.assertTrue(self.monitor.visible(scene(hand_x=180), "blue"))
        self.assertFalse(self.monitor.visible(scene(hand_x=179), "blue"))
        self.assertTrue(self.close(128)["target_visible"])
        decision = self.close(192)
        self.assertEqual(decision["reason"], "missing_intermediate_boundary")
        self.assertFalse(decision["target_visible"])
        self.assertFalse(self.monitor.visible(scene(hand_x=180), "blue"))
        self.assertFalse(self.close(224)["eligible"])

    def test_other_object_registered_to_moving_wrist_vetoes_empty_hand(self):
        for row, height in [(96, 0.77), (128, 0.84), (160, 0.77)]:
            frames = scene(hand_x=180)
            frames["left_wrist"][150:210, 255:304] = (0, 195, 0)
            event = self.monitor.observe(**observation(row, frames, 0.0, height))
        self.assertEqual(event["reason"], "conflicting_wrist_evidence")
        self.assertTrue(event["target_visible"])

    def test_equal_colour_candidates_abstain(self):
        images = scene()
        self.assertTrue(visible(images, "blue"))
        images["head"][140:156, 240:256] = (0, 0, 180)
        self.assertFalse(visible(images, "blue"))

    def test_cans_require_persistent_unique_appearance_and_box(self):
        def instance(x, index, area=300):
            hist = np.zeros(64)
            hist[index] = 1
            return dict(cx=x, cy=149, area=area, score=0.85, hist=hist.tolist())
        tracker = CanIdentity()
        cans = [instance(65, 15), instance(285, 46)]
        box = [instance(155, 8, 2800), instance(280, 20, 430)]
        views = {view: {"beverage can": [], "plastic box": []} for view in VIEWS}
        views["head"] = {"beverage can": cans, "plastic box": box}
        self.assertEqual(set(tracker.track(views, reset=True)["head"]), {"left_can", "right_can"})
        views["head"]["beverage can"] = [instance(75, 15), instance(279, 46)]
        views["left_wrist"]["beverage can"] = [instance(150, 15)]
        self.assertEqual(set(tracker.track(views)["left_wrist"]), {"left_can"})
        views["head"]["beverage can"] = [instance(245, 15)]
        self.assertEqual(tracker.track(views)["head"], {})
        views["head"]["plastic box"] = []
        self.assertEqual(tracker.track(views)["left_wrist"], {})


if __name__ == "__main__":
    unittest.main()

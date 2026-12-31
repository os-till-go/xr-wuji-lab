"""Offline input provenance and camera checks for B01 placement feedback."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from experiments.phase2 import finish_recovery as finish, pi05_policy as policy
from experiments.phase2 import placement_inputs as inputs, placement_views as views, robotwin_probe as probe
from experiments.phase2.paired_replay import read


class Feedback(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.hold = Path(folder.name)
        self.out = self.hold / "predict"
        for index, row in ((20, 640), (21, 648)):
            image = np.full((3, 240, 320), index, np.uint8)
            state = np.full(14, index / 100., dtype=float)
            images = {name: image for name in policy.CAMERAS}
            digests = {role: probe.digest(image.transpose(1, 2, 0)) for role in policy.CAMERAS.values()}
            env = dict(steps=row, done=False, instruction=finish.PROMPT)
            np.savez(self.hold / f"frame-{index}.npz", state=state, **images)
            probe.write_json(self.hold / f"frame-{index}.json",
                             dict(case="B01", native=state.tolist(), rgb=digests, env=env))
        self.old = self.infer(None, self.hold / "frame-20.npz", finish.PROMPT, 62)

    def infer(self, model, frame, prompt, seed):
        obs = policy.observation(frame, prompt)
        state = obs["state"][0]
        image = float(obs["images"]["cam_high"][0, 0, 0])
        actions = np.full((32, 14), state)
        actions[:, 6] = image / 25.
        return dict(frame=frame.name, prompt=prompt, seed=seed, device="cpu", images={"head": image},
                    token_sha256=str(state), action_sha256=probe.digest(actions), actions=actions.tolist())

    def predict(self):
        with patch.object(policy, "load"), patch.object(policy, "infer", side_effect=self.infer):
            return inputs.predict(self.hold, self.out, self.old, self.hold)

    def test_cross_images_and_state_independently_then_repeat_without_overwriting(self):
        report = self.predict()
        self.assertTrue(report["images_changed"] and report["state_tokens_changed"])
        self.assertEqual(report["contrasts"]["original_to_images"]["joint_max_rad"], 0.)
        self.assertAlmostEqual(report["contrasts"]["state_to_fresh"]["left_max"], .04)
        self.assertEqual(report["contrasts"]["original_to_state"]["left_max"], 0.)
        self.assertAlmostEqual(report["contrasts"]["images_to_fresh"]["joint_max_rad"], .01)
        self.assertIsNone(report["profiles"]["original"]["first_left_over_08"])
        self.assertEqual(report["profiles"]["fresh"]["first_left_over_08"], 1)
        self.assertEqual(inputs.load(self.hold, self.out, self.old)["frame"], "frame-21.npz")
        saved = {p: p.stat().st_mtime_ns for p in self.out.iterdir()}
        self.assertEqual(self.predict(), report)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.out.iterdir()}, saved)
        self.assertFalse(list(self.hold.rglob("offline*.npz")))

    def test_reject_injected_synthetic_reply_and_source_drift(self):
        self.predict()
        with self.assertRaisesRegex(ValueError, "wrong placement input"):
            inputs.check_reply(read(self.out / "images.json"), 21, 21)
        repeat = self.out / "repeat.json"
        saved = repeat.read_bytes()
        repeat.write_bytes((self.out / "images.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "prediction drift"):
            inputs.load(self.hold, self.out, self.old)
        repeat.write_bytes(saved)
        source = self.out / "inputs.json"
        data = read(source)
        data["21"]["native"][0] = 2.
        source.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "observation changed"):
            inputs.load(self.hold, self.out, self.old)

    def test_crossed_image_digest_must_match_its_own_camera_source(self):
        self.predict()
        path = self.out / "images.json"
        path.write_text(json.dumps(dict(read(path), images=self.old["images"])))
        with self.assertRaisesRegex(ValueError, "unmatched image"):
            inputs.load(self.hold, self.out, self.old)

    def test_projection_scale_is_in_pixels_per_mm_and_rejects_invalid_calibration(self):
        k = [[300, 0, 160], [0, 300, 120], [0, 0, 1]]
        camera = dict(intrinsic=k, extrinsic=np.eye(4)[:3])
        center, scale = views.project(camera, [0., 0., .5])
        self.assertEqual(center, [160., 120.])
        self.assertAlmostEqual(scale, .6)
        self.assertEqual(views.project(camera, [0., 0., -.5]), (None, None))
        with self.assertRaisesRegex(ValueError, "calibration"):
            views.project(dict(camera, intrinsic=np.zeros((3, 3))), [0., 0., .5])

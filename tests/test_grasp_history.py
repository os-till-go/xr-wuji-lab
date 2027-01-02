"""Historical replay input boundary, action return and reporting checks."""
import csv
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from experiments.grasp_recovery import history


class History(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.spec = history.Source("blocks_ranking_rgb", 33, "B01", False)
        self.image = np.zeros((3, 240, 320), np.uint8)
        self.arrays = {key: self.image for key in history.CAMERAS}
        self.native = np.ones(14)
        self.measured = dict(gripper=.2, end_pose=[0., 0., 1., 1., 0., 0., 0.], contacts="private")
        for index, row in enumerate((0, 32, 33)):
            meta = dict(case=self.spec.case, timestamp_ns=1000 + row,
                        env=dict(task=self.spec.task, seed=100000, steps=row, physics_step=3 * row,
                                 score="private"), native=self.native.tolist(),
                        rgb={role: history.digest(self.image.transpose(1, 2, 0)) for role in history.CAMERAS.values()},
                        measured={side: self.measured for side in history.SIDES}, objects_xyz_wxyz="private")
            (self.folder / f"frame-{index}.json").write_text(json.dumps(meta))
            np.savez(self.folder / f"frame-{index}.npz", state=self.native, mask="private", **self.arrays)
        with (self.folder / "actions.jsonl").open("w") as file:
            for row in range(1, 34):
                action = self.native.copy()
                action[[6, 13]] = [-.05, .85]
                event = dict(env=dict(steps=row, physics_step=3 * row), action=action.tolist(), checks="private",
                             plan=dict(ok=[False, True]))
                print(json.dumps(event), file=file)

    def frames(self):
        return list(history.frames(self.folder, self.spec))

    def test_only_common_inputs_reach_monitor_and_commands_use_last_sent_row(self):
        reset, mid, end = self.frames()
        self.assertEqual(set(mid), {"row", "receipt", "block_end", "captured_ns", "now_ns", "images",
                                    "commands", "measured"})
        self.assertEqual(set(mid["images"]), {"head", "left_wrist", "right_wrist"})
        self.assertEqual(mid["images"]["head"].shape, (240, 320, 3))
        self.assertEqual(set(mid["measured"]["left"]), {"gripper", "end_pose"})
        self.assertEqual(reset["commands"], {"left": 1., "right": 1.})
        self.assertEqual(mid["commands"], {"left": 0., "right": .85})
        self.assertEqual(mid["now_ns"], mid["captured_ns"])
        self.assertEqual([obs["receipt"] for obs in (reset, mid, end)], ["complete"] * 3)

    def test_missing_npz_or_camera_yields_no_visual_evidence(self):
        (self.folder / "frame-1.npz").unlink()
        np.savez(self.folder / "frame-2.npz", state=self.native, cam_high=self.image)
        self.assertEqual([o["images"] is None for o in self.frames()], [False, True, True])

    def test_substituted_rgb_fails_source_integrity(self):
        np.savez(self.folder / "frame-1.npz", state=self.native, **dict(self.arrays, cam_high=self.image + 1))
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.frames()

    def test_cached_can_predictions_bind_to_three_views_and_every_available_frame(self):
        from experiments.grasp_recovery.can_detector import PROMPTS, VIEWS
        cache = self.folder / "detections.jsonl"
        predictions = {view: {prompt: [] for prompt in PROMPTS} for view in VIEWS}
        rows = [dict(frame=f"frame-{i}.npz", rgb=history.read(self.folder / f"frame-{i}.json")["rgb"],
                     detections=predictions) for i in range(3)]
        cache.write_text("".join(json.dumps(row) + "\n" for row in rows))
        lookup = history.CachedCanDetector(self.folder, cache)
        obs = self.frames()[1]
        self.assertEqual(lookup(obs["images"]), predictions)
        obs["images"]["left_wrist"][0, 0, 0] += 1
        with self.assertRaisesRegex(ValueError, "these RGB pixels"):
            lookup(obs["images"])
        cache.write_text(json.dumps(rows[0]))
        with self.assertRaisesRegex(ValueError, "coverage is incomplete"):
            history.CachedCanDetector(self.folder, cache)
        rows[0]["rgb"]["head"] = "different-pixels"
        cache.write_text(json.dumps(rows[0]))
        with self.assertRaisesRegex(ValueError, "differs from recorded RGB"):
            history.CachedCanDetector(self.folder, cache)

    def test_missing_action_and_clock_drift_leave_receipt_unknown(self):
        path = self.folder / "actions.jsonl"
        lines = path.read_text().splitlines(keepends=True)
        del lines[31]
        path.write_text("".join(lines))
        self.assertEqual(self.frames()[1]["receipt"], "unknown")
        self.assertEqual(self.frames()[1]["commands"], {})
        last = json.loads(lines[-1])
        last["env"]["physics_step"] += 1
        lines[-1] = json.dumps(last)
        path.write_text("".join(lines))
        self.assertEqual(self.frames()[2]["receipt"], "unknown")
        with path.open("a") as file:
            file.write("\n" + json.dumps(last))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.frames()

    def test_export_counts_only_intermediate_opportunities_and_is_immutable(self):
        class Observer:
            def __init__(self, task):
                self.task = task

            def observe(self, **obs):
                return dict(state="persistent_miss", reason="fixture", eligible=True)

        with patch.dict(history.SOURCES, {"fixture": self.spec}), patch.object(history, "audit_source") as audit:
            records = {"fixture": history.replay(self.folder, "fixture", Observer)}
            audit.assert_called_once_with(self.folder, "fixture")
        out = self.folder / "result"
        report = history.export(out, records)["fixture"]
        self.assertEqual((report["boundaries"], report["intermediate"], report["eligible_rows"]), (3, 1, [32]))
        with (out / "boundaries.csv").open() as stream:
            self.assertEqual([r["decision_opportunity"] for r in csv.DictReader(stream)], ["0", "1", "0"])
        for line in (out / "evidence.sha256").read_text().splitlines():
            digest, filename = line.split()
            self.assertEqual(digest, sha256((out / filename).read_bytes()).hexdigest())
        with self.assertRaises(FileExistsError):
            history.export(out, records)


if __name__ == "__main__":
    unittest.main()

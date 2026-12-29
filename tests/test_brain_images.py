import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from audit_brain_images import audit


class BrainImages(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.events = self.root / "events.jsonl"
        self.native = self.root / "motion.jsonl"
        self.rows = [dict(event="dispatch", action="first", request_id="1"),
                     dict(event="judgment", action="first", episode="0", step=42, unix_ns=1000),
                     dict(event="dispatch", action="second", request_id="2"),
                     dict(event="rejected", action="second")]
        rid = "a" * 32
        path = self.root / "terminal-frames" / rid
        path.mkdir(parents=True)
        record = dict(recording_id=rid, episode_id="0", status="saved", physics_step=42, action_id="first")
        self.frames, self.blocks = [], []
        for name, color in zip(("camera.front", "camera.left_wrist", "camera.right_wrist"),
                               ("red", "green", "blue")):
            image = Image.new("RGB", (4, 3), color)
            image.save(path / (name + ".png"))
            buf = BytesIO()
            image.save(buf, format="JPEG", quality=80)
            data = buf.getvalue()
            digest = hashlib.sha256(data).hexdigest()
            self.blob = self.root / "attachments/v1/objects" / digest[:2] / digest
            self.blob.parent.mkdir(parents=True, exist_ok=True)
            self.blob.write_bytes(data)
            self.frames.append(dict(camera=name, physics_step=42, sample_phase="post_action",
                                    timestamp_unix_ns="1001", mime_type="image/jpeg", sha256=digest,
                                    width=4, height=3))
            self.blocks.append(dict(type="image", attachment=dict(
                attachmentId="sha256:" + digest, mediaType="image/jpeg", bytes=len(data))))
        self.body = dict(result=dict(action_receipts=[
            dict(executed=True, action_id="first", request_id="1", status="succeeded", recording=record),
            dict(executed=True, action_id="second", request_id="2", status="failed")]),
            visual_feedback=dict(source="action_recording", status="ready", recording_id=rid,
                                 episode_id="0", frames=self.frames))

    def report(self):
        self.native.write_text("".join(json.dumps(r) + "\n" for r in self.rows))
        content = [dict(type="text", text="Error: " + json.dumps(self.body)), *self.blocks]
        self.events.write_text(json.dumps(dict(event=dict(type="tool/result", data=dict(message=dict(content=content))))))
        return audit(self.root, self.root, self.root)

    def test_no_image_expected_for_rejected_plan(self):
        self.assertEqual(self.report(), dict(dispatches=2, judged=1, rejected=1, paired_receipts=2,
                                             verified_image_sets=1, missing_receipts=0, unverified_image_sets=0))

    def test_modified_attachment(self):
        self.blob.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed Brain"):
            self.report()

    def test_stale_frame(self):
        self.frames[-1]["physics_step"] -= 1
        with self.assertRaisesRegex(ValueError, "stale"):
            self.report()

    def test_swapped_camera(self):
        self.frames[0]["camera"], self.frames[1]["camera"] = self.frames[1]["camera"], self.frames[0]["camera"]
        with self.assertRaisesRegex(ValueError, "differ"):
            self.report()

    def test_unmatched_receipt(self):
        self.rows[0]["request_id"] = "different"
        with self.assertRaisesRegex(ValueError, "unmatched Brain"):
            self.report()

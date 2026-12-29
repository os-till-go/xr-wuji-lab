"""Read-only cross-check of action end frames and the images returned to XR Brain."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re

from PIL import Image

CAMERAS = {"camera.front", "camera.left_wrist", "camera.right_wrist"}


def check_attachment(root, attachment, frame):
    digest = frame["sha256"]
    if (not re.fullmatch("[0-9a-f]{64}", digest) or attachment["attachmentId"] != "sha256:" + digest
            or attachment["mediaType"] != "image/jpeg" or frame["mime_type"] != "image/jpeg"):
        raise ValueError("wrong attachment identity")
    data = (root / digest[:2] / digest).read_bytes()
    if len(data) != attachment["bytes"] or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("missing or changed Brain attachment")
    with Image.open(BytesIO(data), formats=["JPEG"]) as image:
        image.load()
        if image.size != (frame["width"], frame["height"]):
            raise ValueError("unexpected display size")


def check_frames(run, objects, message, visual, record, verdict):
    attachments = [i["attachment"] for i in message["content"] if i["type"] == "image"]
    frames = visual["frames"]
    rid = record["recording_id"]
    if (visual["status"] != "ready" or visual["source"] != "action_recording"
            or visual["recording_id"] != rid or not re.fullmatch("[0-9a-f]{32}", rid)
            or record["status"] != "saved" or record["action_id"] != verdict["action"]
            or record["episode_id"] != verdict["episode"] or visual["episode_id"] != verdict["episode"]
            or record["physics_step"] != verdict["step"] or len(frames) != 3
            or {f["camera"] for f in frames} != CAMERAS
            or len({f["timestamp_unix_ns"] for f in frames}) != 1):
        raise ValueError("unmatched post-action frames")
    for frame, attachment in zip(frames, attachments, strict=True):
        if (frame["physics_step"] != verdict["step"] or frame["sample_phase"] != "post_action"
                or int(frame["timestamp_unix_ns"]) <= verdict["unix_ns"]):
            raise ValueError("stale image")
        check_attachment(objects, attachment, frame)
        # Pinned XR visual_result produces an RGB JPEG at quality 80.
        path = run / "terminal-frames" / rid / (frame["camera"] + ".png")
        buf = BytesIO()
        with Image.open(path, formats=["PNG"]) as source:
            rgb = source.convert("RGB")
            rgb.thumbnail((640, 480))
            rgb.save(buf, format="JPEG", quality=80)
        if hashlib.sha256(buf.getvalue()).hexdigest() != frame["sha256"]:
            raise ValueError("worker PNG and Brain JPEG differ")


def audit(job, run, harness):
    rows = [json.loads(line) for line in (run / "motion.jsonl").read_text().splitlines()]
    sent = {r["action"]: r["request_id"] for r in rows if r["event"] == "dispatch"}
    judged = {r["action"]: r for r in rows if r["event"] == "judgment"}
    rejected = {r["action"] for r in rows if r["event"] == "rejected"}
    if (set(sent) != set(judged) | rejected or set(judged) & rejected
            or len(sent) != sum(r["event"] == "dispatch" for r in rows)
            or len(sent) != len(set(sent.values()))):
        raise ValueError("incomplete or duplicate native motion records")
    seen, delivered = set(), set()
    with (job / "events.jsonl").open() as events:
        for line in events:
            event = json.loads(line)["event"]
            if event["type"] != "tool/result":
                continue
            msg = event["data"]["message"]
            for item in msg["content"]:
                if item["type"] != "text":
                    continue
                try:
                    value = json.loads(item["text"].removeprefix("Error: "))
                except json.JSONDecodeError:
                    continue
                if not isinstance(value, dict) or not isinstance(value.get("result"), dict):
                    continue
                visual = value.get("visual_feedback") or {}
                for receipt in value["result"].get("action_receipts", []):
                    if not receipt.get("executed"):
                        continue
                    action = receipt["action_id"]
                    if action not in sent or sent[action] != receipt["request_id"] or action in seen:
                        raise ValueError("unmatched Brain action")
                    seen.add(action)
                    if action in rejected:
                        if receipt.get("recording") or receipt["status"] == "succeeded":
                            raise ValueError("unexpected outcome for rejected plan")
                        continue
                    recording = receipt.get("recording") or {}
                    if recording.get("recording_id") and recording["recording_id"] == visual.get("recording_id"):
                        check_frames(run, harness / "attachments/v1/objects", msg, visual, recording, judged[action])
                        delivered.add(action)
    return dict(dispatches=len(sent), judged=len(judged), rejected=len(rejected),
                paired_receipts=len(seen), verified_image_sets=len(delivered),
                missing_receipts=len(sent.keys() - seen), unverified_image_sets=len(judged.keys() - delivered))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("job", "run", "harness"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    facts = audit(args.job, args.run, args.harness)
    print(json.dumps(facts))
    raise SystemExit(int(bool(facts["missing_receipts"] or facts["unverified_image_sets"] or not facts["judged"])))

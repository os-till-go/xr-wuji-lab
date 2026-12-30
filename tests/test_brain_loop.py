"""Tests for the read-only Brain to RoboTwin boundary. No model or service."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from experiments.phase2.audit_loop import budget_error, trace
from experiments.phase2.audit_probes import check_session
from experiments.phase2.brain import decision, verify_turn
from experiments.phase2.robotwin_probe import digest


class Decisions(unittest.TestCase):
    def test_strict_protocol(self):
        good = dict(frame=1, op="execute", instruction="Lift the can.")
        self.assertEqual(decision(json.dumps(good), 1), good)
        self.assertEqual(decision('{"frame":1,"op":"stop","instruction":""}', 1)["op"], "stop")
        for change in [dict(frame=0), dict(frame=True), dict(instruction=" "), dict(op="move"),
                       dict(op="stop"), dict(actions=[[1.0]])]:
            with self.assertRaises(ValueError):
                decision(json.dumps(dict(good, **change)), 1)
        with self.assertRaises(ValueError):
            decision('{"frame":1,"op":"stop","op":"execute","instruction":"go"}', 1)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        h = hashlib.sha256(b"xyz").hexdigest()
        self.obj = self.root / h[:2] / h
        self.obj.parent.mkdir()
        self.obj.write_bytes(b"xyz")
        self.items = [dict(type="text", text="review frame 1")]
        msg = self.items.copy()
        for name in ("head", "left_wrist", "right_wrist"):
            self.items.append(dict(type="image", data="eHl6", name=name))
            msg.append(dict(type="image", attachment=dict(name=name, mediaType="image/png", attachmentId="sha256:"+h)))
        self.events = [
            dict(type="turn/start", data=dict(turn=2)),
            dict(type="user/message", data=dict(content=msg)),
            dict(type="assistant/message", data=dict(turn=2, message=dict(
                source=dict(kind="model", model="G"), content=[dict(type="text", text="decision")]))),
            dict(type="turn/end", data=dict(turn=2, reason=dict(kind="completed"))),
        ]

    def verify(self):
        return verify_turn(self.events, self.items, "G", self.root)

    def test_per_reply_source_without_repeated_context_event(self):
        self.assertEqual(self.verify(), "decision")
        self.events[2]["data"]["message"]["source"]["model"] = "other"
        with self.assertRaises(ValueError):
            self.verify()

    def test_unexpected_context_or_tool(self):
        for item in [dict(type="request/context", data=dict(model="other")),
                     dict(type="tool/call", data={}), dict(type="permission/preset", data={})]:
            self.events.append(item)
            with self.assertRaises(ValueError):
                self.verify()
            self.events.pop()

    def test_attachment_corruption(self):
        self.obj.write_bytes(b"new")
        with self.assertRaises(ValueError):
            self.verify()

    def test_unmatched_prompt(self):
        self.items[0] = dict(type="text", text="review frame 0")
        with self.assertRaises(ValueError):
            self.verify()

    def test_probe_marks_bad_model_json_without_accepting_a_report(self):
        encoded = json.dumps(self.items, sort_keys=True, separators=(",", ":")).encode()
        probe = dict(frame=1, content_sha256=hashlib.sha256(encoded).hexdigest(), final=True)
        folder = self.root / "sample"
        folder.mkdir()
        for name, data in [("probe", probe), ("input-1", dict(content=self.items)), ("accepted-1", dict(accepted=True)),
                           ("session", dict(model="G")), ("events-1", self.events)]:
            (folder / (name + ".json")).write_text(json.dumps(data))
        self.assertEqual(check_session(folder, self.root, "G", probe)[2]["op"], "invalid")
        value = dict(frame=1, op="execute", instruction="lift")
        self.events[2]["data"]["message"]["content"][0]["text"] = json.dumps(value)
        (folder / "events-1.json").write_text(json.dumps(self.events))
        (folder / "decision-1.json").write_text(json.dumps(value))
        self.assertEqual(check_session(folder, self.root, "G", probe)[2]["op"], "invalid_terminal")
        (folder / "report.json").write_text("{}")
        with self.assertRaises(ValueError):
            check_session(folder, self.root, "G", probe)

    def test_budget_refusal_requires_provider_error_without_a_decision(self):
        failure = dict(kind="error", error=dict(message='422: {"type":"budget_exceeded"}'))
        events = [*self.events[:2], dict(type="turn/end", data=dict(turn=2, reason=failure))]
        budget_error(events, "G")
        for extra in [self.events[2], dict(type="tool/call"), dict(type="permission/preset"),
                      dict(type="request/context", data=dict(model="other"))]:
            with self.assertRaises(ValueError):
                budget_error(events + [extra], "G")
        for message in ['429: {"type":"budget_exceeded"}', '422: {"type":"invalid_request"}']:
            failure["error"]["message"] = message
            with self.assertRaises(ValueError):
                budget_error(events, "G")


class MotionTrace(unittest.TestCase):
    def test_early_success_and_unmatched_tail(self):
        values = np.zeros((32, 14))
        reply = dict(actions=values.tolist(), action_sha256=digest(values))
        start = dict(done=False, steps=0, physics_step=0, success=False)
        end = dict(done=True, steps=1, physics_step=2, success=True)
        row = dict(env=end, action=[0.] * 14, checks=[[1, False], [2, True]])
        trace([row], start, end, reply)
        for change in [dict(checks=[[2, True]]), dict(checks=[[1, True], [2, False]]),
                       dict(action=[1.] * 14), dict(env=dict(end, steps=2))]:
            with self.assertRaises(ValueError):
                trace([dict(row, **change)], start, end, reply)
        with self.assertRaises(ValueError):
            trace([row], start, end, dict(reply, action_sha256="changed"))


class OraDiagnostics(unittest.TestCase):
    def test_columns_and_xyzw(self):
        from experiments.phase2.ora_frames import measured, rot6d

        arm = dict(end_pose=[1, 2, 3, 0, 0, 2**-0.5, 2**-0.5], gripper=0.75, reference_frame="world")
        state = measured(dict(measured=dict(left=arm, right=dict(arm, gripper=0.125))))
        np.testing.assert_allclose(state[:10], [1, 2, 3, 0, 1, 0, -1, 0, 0, 0.25], atol=1e-12)
        self.assertEqual(state[-1], 0.875)
        np.testing.assert_allclose(rot6d(state[3:9]), [[0, -1, 0], [1, 0, 0], [0, 0, 1]], atol=1e-12)

    def test_invalid_pose(self):
        from experiments.phase2.ora_frames import rotation, rot6d

        with self.assertRaises(ValueError):
            rot6d([1, 0, 0, 1, 0, 0])
        with self.assertRaises(ValueError):
            rotation([0, 0, 0, 0])

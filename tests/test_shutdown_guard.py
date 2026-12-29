import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shutdown_guard import ADDRESS, audit, first_stop_allowed, motion_errors, terminal_stop
from sim_watch import Gate, Trace, request_stop
from test_ready import idle


class Shutdown(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job = Path(tmp.name)
        self.run = self.job / "run"
        self.run.mkdir()
        self.slot = dict(idle(), stop_epoch=3)
        self.save("out.json", str(self.run))
        self.save("gateway-pre-send.json", self.slot)
        self.save("after.json", self.slot)
        self.save("accepted.json", {"accepted": True})
        self.save("events.jsonl", {"event": {"seq": 0, "type": "turn/end"}})
        self.save("closed.json", [{"event": {"type": "permission/preset",
                                            "data": {"preset": "workspace-write"}}}])
        Trace(self.run, None).emit("ready")
        self.receipt = dict(ok=True, terminal=True, outcome="terminal", pending=False,
                            blocked=False, stop_unconfirmed=False, dispatched=True,
                            stop_epoch=4, request_id="one", safe_stop=dict(ok=True, pending=False),
                            gateway=self.slot["gateway"])

    def save(self, name, value):
        (self.job / name).write_text(json.dumps(value), encoding="utf8")

    def test_turn_end_with_matched_motion(self):
        trace = Trace(self.run, "a")
        trace.emit("dispatch")
        trace.emit("worker_start", step=0)
        trace.emit("plan", step=0)
        trace.emit("progress", step=100)
        trace.emit("feedback", step=347, reached=True)
        trace.emit("judgment", step=347)
        trace.emit("reply")
        request_stop(self.run, "turn_end")
        self.assertEqual(audit(self.job, self.run), [])
        self.save("after.json", dict(self.slot, stop_epoch=4))
        self.assertIn("gateway_epoch_changed", audit(self.job, self.run))

    def test_rap_stop_precedes_cleanup(self):
        Gate(self.run, 30).stop()
        self.assertFalse(first_stop_allowed(self.run, self.slot))
        self.assertIn("stop_unconfirmed", audit(self.job, self.run))

    def test_idle_handoff_after_b02_arrival_is_still_unconfirmed(self):
        trace = Trace(self.run, "one")
        trace.emit("dispatch", request_id="move", window_s=30)
        trace.emit("worker_start", step=0)
        trace.emit("feedback", step=974, reached=True)
        trace.emit("judgment", step=974, done=False, success=False, completion="target_reached")
        trace.emit("reply")
        Gate(self.run, 30).stop()
        self.save("stop.suppressed.json", {"reason": "inbound"})
        self.save("cancel.intent", 1)
        self.save("cancel.receipt", {"accepted": True})
        self.assertFalse(first_stop_allowed(self.run, self.slot))
        before = {p: p.read_bytes() for p in self.job.rglob("*") if p.is_file()}
        self.assertEqual(audit(self.job, self.run), ["stop_unconfirmed", "stop_uncertain"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.job.rglob("*") if p.is_file()})

    def handoff(self):
        Gate(self.run, 30).stop()
        stop = json.loads((self.run / "STOP").read_text())
        self.save("stop.suppressed.json", dict(at=stop["unix_ns"] / 1e9 + 1, reason="prior or uncertain stop"))
        self.save("before-stop.json", self.slot)
        self.save("cancel.intent", 1)
        self.save("cancel.receipt", dict(accepted=True))
        common = dict(request_id="r", operation_id="o", status="succeeded", outcome="result",
                      stopped=True, mono_ns=stop["mono_ns"] + 1)
        self.save("run/rap-stop.jsonl", dict(common, ownership_handoff=True, unix_ns=stop["unix_ns"] + 1))
        self.client = dict(common, event="completed", handoff=True, request_match=True)
        self.save("client.jsonl", self.client)
        return self.job / "client.jsonl"

    def test_independent_handoff(self):
        path = self.handoff()
        self.assertIn("stop_unconfirmed", audit(self.job, self.run))
        self.assertEqual(audit(self.job, self.run, handoff_client=path), [])
        self.assertTrue(audit(self.job, self.run, handoff_client=self.run / "rap-stop.jsonl"))
        self.save("stop.intent", 1)
        self.assertTrue(audit(self.job, self.run, handoff_client=path))

    def test_mismatched_handoff(self):
        path = self.handoff()
        for change in (dict(request_id="x"), dict(operation_id=""), dict(handoff=False),
                       dict(event="accepted"), dict(stopped=False), dict(request_match=False),
                       dict(mono_ns=1), dict(outcome="stopped"), dict(status="failed")):
            self.save("client.jsonl", dict(self.client, **change))
            self.assertTrue(audit(self.job, self.run, handoff_client=path), change)
        path.write_text((json.dumps(self.client) + "\n") * 2)
        self.assertTrue(audit(self.job, self.run, handoff_client=path))

    def test_handoff_requires_release(self):
        path = self.handoff()
        self.save("after.json", dict(self.slot, busy=True))
        self.assertIn("gateway_release_missing", audit(self.job, self.run, handoff_client=path))
        self.save("after.json", dict(self.slot, stop_epoch=4))
        self.assertIn("gateway_epoch_changed", audit(self.job, self.run, handoff_client=path))

    def test_late_motion_record_despite_matched_reply_and_terminal_stop(self):
        trace = Trace(self.run, "one")
        trace.emit("dispatch")
        request_stop(self.run, "episode_timeout")
        trace.emit("judgment", step=974, success=True)
        trace.emit("reply")
        self.save("stop.intent", 1)
        self.save("stop.receipt", self.receipt)
        self.save("after.json", dict(self.slot, stop_epoch=4))
        self.assertEqual(audit(self.job, self.run), ["motion_at_or_after_stop"])

    def test_invalid_motion_clock(self):
        trace = Trace(self.run, "one")
        trace.emit("dispatch")
        trace.emit("reply")
        request_stop(self.run, "turn_end")
        rows = [json.loads(line) for line in (self.run / "motion.jsonl").read_text().splitlines()]
        for stamp in (None, True, -1, rows[1]["mono_ns"] - 1, float("nan")):
            rows[2]["mono_ns"] = stamp
            (self.run / "motion.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            self.assertIn("invalid_motion_clock", audit(self.job, self.run))

    def test_inbound_after_local_stop(self):
        request_stop(self.run, "episode_timeout")
        self.assertTrue(first_stop_allowed(self.run, self.slot))
        Gate(self.run, 30).stop()
        self.assertFalse(first_stop_allowed(self.run, self.slot))
        self.assertEqual(json.loads((self.run / "STOP").read_text())["cause"], "episode_timeout")

    def test_unknown_tool_result_cannot_trigger_another_stop(self):
        request_stop(self.run, "unknown_ack")
        self.assertFalse(first_stop_allowed(self.run, self.slot))
        self.assertIn("uncertain_receipt", audit(self.job, self.run))

    def test_no_stop_when_gateway_uncertain(self):
        request_stop(self.run, "operator")
        for patch in [dict(stopping=True), dict(available=False), dict(stop_unconfirmed=True),
                      dict(reservation_revoked=True), dict(address="other")]:
            bad = dict(self.slot, gateway=dict(self.slot["gateway"], **patch))
            self.assertFalse(first_stop_allowed(self.run, bad))
        for slot in [{}, None, dict(self.slot, outcome="unknown"), dict(self.slot, blocked=True)]:
            self.assertFalse(first_stop_allowed(self.run, slot))

    def test_confirmed_only_for_current_epoch(self):
        request_stop(self.run, "episode_timeout")
        self.save("stop.intent", 1)
        self.save("stop.receipt", self.receipt)
        self.save("after.json", dict(self.slot, stop_epoch=4))
        self.assertEqual(audit(self.job, self.run), [])
        self.save("stop.receipt", dict(self.receipt, stop_epoch=3))
        self.assertIn("wrong_stop_epoch", audit(self.job, self.run))
        for key in self.receipt:
            self.assertFalse(terminal_stop({k: v for k, v in self.receipt.items() if k != key}), key)

    def test_c04_missing_receipt_and_release(self):
        request_stop(self.run, "rap_stop")
        self.save("stop.intent", 1)
        (self.job / "after.json").unlink()
        self.assertEqual(audit(self.job, self.run), ["stop_unconfirmed", "gateway_release_missing"])
        self.save("after.json", self.slot)
        self.assertIn("stop_unconfirmed", audit(self.job, self.run))

    def test_plan_and_feedback_must_match_pending_action(self):
        for event in ("plan", "feedback"):
            folder = self.job / event
            folder.mkdir()
            Trace(folder, None).emit("ready")
            Trace(folder, "one").emit("dispatch")
            Trace(folder, "other").emit(event)
            request_stop(folder, "turn_end")
            stop = json.loads((folder / "STOP").read_text())
            self.assertEqual(motion_errors(folder, stop), ["unexpected_motion"])

    def test_motion_identity_and_stop_boundary(self):
        Trace(self.run, "one").emit("dispatch")
        Trace(self.run, "two").emit("reply")
        request_stop(self.run, "turn_end")
        self.assertIn("unmatched_reply", audit(self.job, self.run))

    def test_no_teardown_with_post_stop_dispatch_or_damaged_evidence(self):
        request_stop(self.run, "turn_end")
        Trace(self.run, "one").emit("dispatch")
        self.assertIn("invalid_dispatch", audit(self.job, self.run))
        self.save("out.json", str(self.job))
        self.assertIn("wrong_run", audit(self.job, self.run))
        self.save("events.jsonl", None)
        self.assertIn("incomplete_evidence", audit(self.job, self.run))

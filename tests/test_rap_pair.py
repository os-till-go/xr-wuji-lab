import json
import unittest
from unittest.mock import Mock

from check_rap_pair import check_pair, wait_ready


class ProbeTests(unittest.TestCase):
    def test_refusal_preserves_final_sample(self):
        local = Mock()
        example = {"ok": False, "error": "Connection refused: private-detail"}
        mcp = Mock(return_value={"result": {"content": [{"text": json.dumps(example)}]}})
        rows = list(check_pair(local, mcp))
        self.assertEqual([r["status"] for r in rows], ["ok", "refused", "ok"])
        self.assertNotIn("private-detail", str(rows))
        mcp.assert_called_once_with("tools/call", {
            "name": "rap", "arguments": {"op": "status"}})
        self.assertEqual(local.call_count, 2)

    def test_malformed_reply_fails_closed(self):
        rows = list(check_pair(Mock(), Mock(return_value={})))
        self.assertEqual(rows[1]["status"], "error")

    def test_ready(self):
        mcp = Mock(return_value={"result": {"content": [{"text": '{"ok":true}'}]}})
        rows = list(check_pair(Mock(), mcp))
        self.assertTrue(all(row["status"] == "ok" for row in rows))

    def test_only_bracketed_refusals_retry(self):
        def reply(ok):
            data = {"ok": ok, "error": "" if ok else "Connection refused"}
            return {"result": {"content": [{"text": json.dumps(data)}]}}

        records = []
        validate = Mock()
        mcp = Mock(side_effect=[reply(False), reply(True)])
        self.assertTrue(wait_ready(Mock(), mcp, validate, records.append, Mock()))
        self.assertEqual(validate.call_count, 2)
        self.assertEqual([r[1]["status"] for r in records], ["refused", "ok"])

        mcp = Mock(return_value=reply(False))
        failed = Mock(side_effect=RuntimeError("Connection refused"))
        self.assertFalse(wait_ready(failed, mcp, validate, records.append, Mock()))
        self.assertEqual(mcp.call_count, 1)

    def test_persistent_refusal_stops(self):
        mcp = Mock(return_value={"result": {"content": [
            {"text": '{"ok":false,"error":"Connection refused"}'}]}})
        delays = []
        self.assertFalse(wait_ready(Mock(), mcp, Mock(), Mock(), delays.append))
        self.assertEqual(sum(delays), 121)
        self.assertEqual(mcp.call_count, 9)

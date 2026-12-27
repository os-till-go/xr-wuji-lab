import json
import unittest
from unittest.mock import Mock

from check_rap_pair import check_pair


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

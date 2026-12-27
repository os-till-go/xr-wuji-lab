import unittest

from check_gateway import blockers


class TestGate(unittest.TestCase):
    def test_stopped_and_released(self):
        status = dict(ok=True, busy=False, accepting_actions=True, ownership_known=True,
                      paused=False, human_hold=False, blocked=False, stop_unconfirmed=False,
                      outcome="idle", active_task_id=None, active_request_id=None,
                      active_action_id=None, gateway=dict(
                          available=True, owner=None, request_id=None, reservation=None,
                          holder=None, stopping=False, blocked="", stop_unconfirmed=False))
        self.assertEqual(blockers(status), [])
        for field in ("blocked", "stop_unconfirmed", "holder", "reservation"):
            for value in (True, None):
                gateway = dict(status["gateway"], **{field: value})
                if value is None:
                    del gateway[field]
                self.assertIn("gateway." + field, blockers(dict(status, gateway=gateway)))
        self.assertTrue(blockers(dict(status, busy=0)))
        self.assertTrue(blockers(dict(status, accepting_actions=False)))
        self.assertTrue(blockers({}))

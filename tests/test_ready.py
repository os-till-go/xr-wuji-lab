"""The readiness path may read status but must never submit or restart a task."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import lab
from check_rap_pair import validate_machines, wait_ready
from sim_watch import Gate, Trace, check_window, request_stop


def reply(**data):
    return {"result": {"content": [{"text": json.dumps(data)}]}}


def idle():
    return dict(ok=True, busy=False, accepting_actions=True, ownership_known=True,
                paused=False, human_hold=False, blocked=False, stop_unconfirmed=False,
                outcome="idle", active_task_id=None, active_request_id=None, active_action_id=None,
                gateway=dict(available=True, address="127.0.0.1:50055", reservation_revoked=False, owner=None, request_id=None, reservation=None,
                             holder=None, stopping=False, blocked="", stop_unconfirmed=False))


class Platform(unittest.TestCase):
    def setUp(self):
        self.live = dict(healthy=True, busy=False, control_error="")
        self.runtime = "wuji-lab-sim"

    def check(self, gateway, runtime=None):
        mcp = Mock(side_effect=[reply(ok=True, runtime=runtime or self.runtime, status=self.live),
                                reply(**gateway),
                                reply(ok=True, target=dict(machineId=self.runtime, address="127.0.0.1:50055"))])
        result = wait_ready(Mock(), mcp, Mock(), Mock(), Mock(), strict=True)
        ops = [call.args[1]["arguments"]["op"] for call in mcp.call_args_list]
        self.assertEqual(ops, ["status", "action_status", "brain_simulation_target"] if result else ["status"])
        return result

    def test_prelaunch_only_reads_slot(self):
        from check_rap_pair import prelaunch
        machines = Mock(return_value=[dict(id='wuji-lab-sim', enabled=True, address='127.0.0.1:50055')])
        state = idle()
        state['gateway'].update(address='127.0.0.1:50055', reservation_revoked=False)
        for field, value in [(None, None), ('stop_unconfirmed', True),
                             ('reservation_revoked', True), ('address', 'another')]:
            snapshot = dict(state, gateway=state['gateway'].copy())
            if field:
                snapshot['gateway'][field] = value
            mcp = Mock(return_value=reply(**snapshot))
            self.assertEqual(bool(prelaunch(machines, mcp)), bool(field))
            mcp.assert_called_once_with('tools/call', dict(name='rap', arguments=dict(op='action_status')))

    def test_verified(self):
        self.assertTrue(self.check(idle()))

    def test_reject_stale_or_unhealthy(self):
        self.assertFalse(self.check(idle(), "wrong"))
        for key, value in (("busy", True), ("healthy", False), ("control_error", "unknown")):
            with patch.dict(self.live, {key: value}):
                self.assertFalse(self.check(idle()))

    def test_unknown_stop(self):
        with self.assertRaisesRegex(RuntimeError, "gateway"):
            self.check(dict(idle(), stop_unconfirmed=True))

    def test_missing_or_wrong_brain_binding(self):
        from check_rap_pair import check_brain_target
        for target in (None, {}, dict(machineId=self.runtime, address="other"),
                       dict(machineId="other", address="127.0.0.1:50055")):
            mcp = Mock(return_value=reply(ok=True, target=target))
            with self.assertRaisesRegex(RuntimeError, "Brain direct simulation"):
                check_brain_target(mcp)
            mcp.assert_called_once_with("tools/call", dict(name="rap", arguments=dict(op="brain_simulation_target")))

    def test_no_extra_devices(self):
        sim = dict(id=self.runtime, enabled=True, address="127.0.0.1:50055")
        validate_machines([sim])
        for devices in ([], [sim, sim], [dict(sim, address="10.0.0.2:50055")]):
            with self.assertRaises(RuntimeError):
                validate_machines(devices)


class Guard(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.worker = Mock(closed=False)
        self.worker.call.return_value = {"completion": "commands_sent"}

    def test_admit_only_after_live_checks(self):
        from rap.model import ActionContext
        gate = Gate(self.folder, 30, require_platform=True)
        with self.assertRaisesRegex(RuntimeError, "preflight"):
            gate.execute(self.worker, [], ActionContext("first"))
        self.worker.call.assert_not_called()
        (self.folder / "platform_verified").touch()
        gate.execute(self.worker, [], ActionContext("next"))
        self.worker.call.assert_called_once()

    def test_stop_is_irreversible_for_this_run(self):
        from rap.model import ActionContext
        gate = Gate(self.folder, 30)
        gate.stop()
        request_stop(self.folder, "later")
        self.assertEqual(json.loads((self.folder / "STOP").read_text())["cause"], "rap_stop")
        with self.assertRaises(RuntimeError):
            Gate(self.folder, 30).execute(self.worker, [], ActionContext("again"))
        self.worker.call.assert_not_called()

    def test_episode_deadline_during_motion(self):
        trace = Trace(self.folder, "active", deadline_ns=101)
        with patch("sim_watch.time.monotonic_ns", return_value=100):
            trace.checkpoint(512)
        with patch("sim_watch.time.monotonic_ns", return_value=101):
            with self.assertRaises(TimeoutError):
                trace.checkpoint(513)
        with self.assertRaises(RuntimeError):
            check_window(self.folder, None)
        self.assertEqual(json.loads((self.folder / "motion.jsonl").read_text())["step"], 513)

    def launch(self, failure=None):
        (self.folder / "reset_verified").write_text(str(time.monotonic_ns() + 10**10))
        (self.folder / "rap_listening").touch()
        args = SimpleNamespace(platform_python="platform_python")
        with patch("lab.subprocess.Popen") as popen, patch("lab.subprocess.run", side_effect=failure) as run:
            server = popen.return_value.__enter__.return_value
            server.poll.side_effect = lambda: 0 if server.wait.called else None
            lab.launch_monitored(["server"], {}, self.folder, {"instruction": "task"}, args)
            self.assertIn("--strict", run.call_args.args[0])
            server.terminate.assert_not_called()

    def test_launch_passes(self):
        with redirect_stdout(StringIO()) as output:
            self.launch()
        self.assertIn("Submit once", output.getvalue())
        self.assertTrue((self.folder / "platform_verified").exists())

    def test_unconfirmed_gateway_blocks_before_creating_run(self):
        import sys
        argv = ['lab.py', 'robotwin', '--case', 'B01', '--sim-write',
                '--continuous', '--platform-python', sys.executable]
        with patch.object(lab, 'ROOT', self.folder), patch.object(sys, 'argv', argv), \
             patch('lab.check_sources'), patch('lab.twin_args', return_value=['not-run']), \
             patch('lab.prepare_sim') as prepare, \
             patch('lab.subprocess.run', side_effect=subprocess.CalledProcessError(1, 'read')) as pre:
            with self.assertRaises(subprocess.CalledProcessError):
                lab.main()
            self.assertEqual(pre.call_args.args[0][-1], '--gateway-only')
            self.assertFalse((self.folder / 'runs').exists())
            prepare.assert_not_called()

    def test_no_prompt_on_failed_check(self):
        with redirect_stdout(StringIO()) as output, self.assertRaises(subprocess.CalledProcessError):
            self.launch(subprocess.CalledProcessError(1, ["probe"]))
        self.assertNotIn("Submit once", output.getvalue())
        self.assertFalse((self.folder / "platform_verified").exists())
        self.assertTrue((self.folder / "STOP").exists())

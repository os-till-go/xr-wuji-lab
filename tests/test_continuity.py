"""CPU regression checks, including the private RAP adapter and native execution loop."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import lab
from rap.model import ActionContext
from sim_budget import monitor, stage
from sim_watch import Gate, status


class TestContinuity(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.gate = Gate(self.folder, 30)
        self.worker = Mock(closed=False)
        self.worker.call.return_value = {"completion": "target_reached"}

    def call(self, action="a", request="first"):
        return self.gate.execute(self.worker, [], ActionContext(action, request_id=request))

    def test_late_and_duplicate(self):
        with patch("sim_watch.time.monotonic", side_effect=[10, 40]):
            with self.assertRaises(TimeoutError):
                self.call()
        self.assertEqual(status(self.folder)["last"]["cause"], "late_reply")
        with self.assertRaises(RuntimeError):
            self.call("b", "second")
        self.assertEqual(self.worker.call.call_count, 1)

    def test_cancel_while_executing(self):
        context = ActionContext("a")
        def cancel(*args, **kwargs):
            context.cancelled.set()
            return {"completion": "commands_sent"}
        self.worker.call.side_effect = cancel
        with self.assertRaises(TimeoutError):
            self.gate.execute(self.worker, [], context)
        self.assertTrue(self.gate.blocked)
        self.assertEqual(status(self.folder)["last"]["cause"], "cancelled")

    def test_lost_reply(self):
        self.worker.call.side_effect = EOFError()
        with self.assertRaises(EOFError):
            self.call()
        self.assertIsNone(status(self.folder)["judgment"])
        with self.assertRaises(RuntimeError):
            self.call("b", "second")
        self.worker.call.assert_called_once()

    def test_known_rejection_permits_new_request_only(self):
        self.worker.call.side_effect = [{"lab_rejected": "IK failed"}, {"completion": "commands_sent"}]
        with self.assertRaisesRegex(ValueError, "IK"):
            self.call()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.call("b")
        self.call("c", "new")
        self.assertEqual(self.worker.call.call_count, 2)

    def test_different_resets_abort(self):
        def run(cmd, **kwargs):
            if cmd[-1] != "check":
                folder = Path(cmd[cmd.index("--out")+1])
                folder.mkdir()
                (folder / "diagnosis.json").write_text('{"passed":true}')
                (folder / "reset.json").write_text(json.dumps({"arms": folder.name}))
        args = SimpleNamespace(device="cpu", planner="mplib_RRT")
        with patch("lab.subprocess.run", side_effect=run), patch("socket.socket"):
            with self.assertRaisesRegex(RuntimeError, "changed"):
                lab.prepare_sim(args, lab.cases()["B01"], self.folder)
        self.assertFalse((self.folder / "reference.json").exists())

    def test_requires_sim_write(self):
        with patch("sys.stderr"), patch.object(sys, "argv", ["lab.py","robotwin","--continuous"]), \
                patch("lab.check_sources"), patch("lab.subprocess.call") as launch:
            with self.assertRaises(SystemExit) as exc:
                lab.main()
            self.assertEqual(exc.exception.code, 2)
            launch.assert_not_called()

    def test_staged_worker_and_adapter(self):
        root = stage(lab.RAP / "rap", self.folder / "runtime")
        monitor(root, 30)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            map(str, (root, lab.ROOT, lab.ROOT / "tests"))))
        subprocess.run([sys.executable, "-c", STAGED], cwd=self.folder, env=env, check=True)


    def test_stop_over_local_rap(self):
        root = stage(lab.RAP / "rap", self.folder / "runtime")
        monitor(root, 30)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            map(str, (root, lab.ROOT, lab.ROOT / "tests"))))
        subprocess.run([sys.executable, "-c", SETUP + STOP],
                       cwd=self.folder, env=env, check=True, timeout=45)

    def test_local_teardown_does_not_claim_inbound_stop(self):
        root = stage(lab.RAP / "rap", self.folder / "runtime")
        monitor(root, 30)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            map(str, (root, lab.ROOT, lab.ROOT / "tests"))))
        subprocess.run([sys.executable, "-c", SETUP + CLOSE],
                       cwd=self.folder, env=env, check=True, timeout=45)

    def test_failed_stop_is_recorded_without_confirmation(self):
        root = stage(lab.RAP / "rap", self.folder / "runtime")
        monitor(root, 30)
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            map(str, (root, lab.ROOT, lab.ROOT / "tests"))))
        subprocess.run([sys.executable, "-c", SETUP + FAILED_STOP],
                       cwd=self.folder, env=env, check=True, timeout=45)


CLOSE = """
import asyncio
from rap.runtime import Runtime
from rap.adapters.robotwin.sim_watch import request_stop

async def check():
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id="wuji-lab-sim", env=adapter.env)
    request_stop(Path.cwd(), "turn_end")
    worker.call = Mock(wraps=worker.call)
    await runtime.close()
    worker.call.assert_called_once_with("stop")
    assert adapter.lab_gate.blocked
    assert status(Path.cwd())["stop_cause"] == "turn_end"
    assert not Path("rap_stop_seen").exists()
    assert not Path("rap-stop.jsonl").exists()
asyncio.run(check())
"""


FAILED_STOP = """
import asyncio
from rap.runtime import Runtime
from rap.protocol import rap_pb2 as pb

async def check():
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id="wuji-lab-sim", env=adapter.env)
    from rap.io import CapabilityIO
    from rap.model import struct
    runtime.io = CapabilityIO(runtime)
    target = next(cap for cap in runtime.io.capabilities.values() if cap.capability == "stop")
    request = pb.WriteInput(request_id="stop-failed", targets=[
        pb.WriteTarget(instance_id=target.instance_id, capability="stop",
                       values=struct({"reason": "platform ownership handoff"}))])
    original = worker.call
    worker.call = Mock(side_effect=EOFError("lost worker reply"))
    try:
        try:
            async for _ in runtime.io.dispatch(request, None):
                raise AssertionError("unexpected successful stop")
        except Exception as exc:
            assert "lost worker reply" in str(exc), exc
        receipt = json.loads(Path("rap-stop.jsonl").read_text())
        assert receipt["request_id"] == request.request_id
        assert receipt["status"] == "failed" and receipt["stopped"] is False
        assert Path("rap_stop_seen").exists() and Path("STOP").exists()
        worker.call.assert_called_once_with("stop")
    finally:
        worker.call = original
        await runtime.close()
asyncio.run(check())
"""


STOP = """
import asyncio
from rap.runtime import Runtime
from rap.server import start_server
from rap.client import Client
from rap.protocol import rap_pb2 as pb

async def check():
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id="wuji-lab-sim", env=adapter.env)
    server, port = await start_server(runtime, bind="127.0.0.1:0")
    try:
        async with Client(f"127.0.0.1:{port}") as client:
            desc = await client.describe(timeout=5)
            key = next(c for c in desc.capabilities if c.capability == "stop")
            from rap.model import struct
            stop = pb.WriteTarget(instance_id=key.instance_id, capability=key.capability,
                                  values=struct({"reason": "platform ownership handoff"}))
            request = pb.WriteInput(request_id="stop-local", targets=[stop])
            replies = [m async for m in client.write(iter([request]), timeout=5)]
            assert replies[-1].status == "succeeded", replies
            receipt = json.loads(Path("rap-stop.jsonl").read_text())
            assert receipt["ownership_handoff"] and receipt["stopped"] is True
            assert receipt["request_id"] == request.request_id
            assert receipt["operation_id"] == replies[-1].operation_id
            assert receipt["status"] == replies[-1].status
            assert receipt["outcome"] == replies[-1].WhichOneof("outcome")
            assert status(Path.cwd())["stop_cause"] == "rap_stop"
            from sim_episode import target
            arm = target(dict(operation="grip", arm="left", opening=0.5), worker.arms)
            request = pb.WriteInput(request_id="after-stop", targets=[arm])
            replies = [m async for m in client.write(iter([request]), timeout=5)]
            assert replies[-1].status != "succeeded", replies
            assert worker.state["physics_step"] == 0
            original = worker.call
            worker.call = Mock(side_effect=EOFError("missing stop receipt"))
            try:
                adapter.stop()
            except EOFError:
                pass
            else:
                raise AssertionError("reported stop with no worker receipt")
            finally:
                worker.call = original
    finally:
        await server.stop(0)
        await runtime.close()
asyncio.run(check())
"""


SETUP = """
import base64
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from rap.model import ActionContext, ActionFailed
from rap.adapters.robotwin.adapter import RobotwinAdapter
from rap.adapters.robotwin.worker import Env
from rap.adapters.robotwin.sim_watch import run_worker, status
from test_sorting import Worker
from sim_episode import rgb_digest
import lab

spec = lab.cases()['C01']
worker = Worker(spec)
digest = rgb_digest(base64.b64decode(worker.png))
ref = dict(**spec, arms=worker.arms,
           reset_camera_rgb_sha256=dict.fromkeys(['head','left_wrist','right_wrist'], digest))
Path('reference.json').write_text(json.dumps(ref))
adapter = RobotwinAdapter(worker)
assert status(Path.cwd())['last']['event'] == 'ready'
try:
    adapter.reset_env()
except ValueError:
    pass
else:
    raise AssertionError('unexpected reset')
"""

STAGED = SETUP + """
env = Env.__new__(Env)
env.steps, env.seed, env.task, env.episode_num = 0, spec['seed'], spec['task'], 0
env.env = SimpleNamespace(eval_success=False, take_action_cnt=0, step_lim=800,
                          scene=Mock(), check_success=lambda: env.steps == 122)
env._plan = lambda t: ('left', 2, None, None, None)
env._feedback = lambda t: {'target_reached': False}
def invoke(method, **params):
    assert method == 'execute'
    return run_worker(env, params)
worker.call = invoke
try:
    adapter.execute([{'action': {'completion': 'target_reached'}}], ActionContext('abc'))
except ActionFailed:
    pass
else:
    raise AssertionError('expected non-arrival receipt')
rows = [json.loads(s) for s in Path('motion.jsonl').read_text().splitlines()]
assert {'dispatch','worker_start','plan','feedback','progress','judgment','reply'} <= {r['event'] for r in rows}
assert [r['step'] for r in rows if r['event']=='feedback'] == list(range(2, 122, 10))
assert status(Path.cwd())['judgment']['success'] is True
assert status(Path.cwd())['judgment']['step'] == 122
assert status(Path.cwd())['judgment']['completion'] == 'not_reached'
assert env.env.scene.step.call_count == 122
# An arm plan adds 250 settling steps. The first feedback point is step 252.
import numpy as np
env.steps, env.env.eval_success, env.env.take_action_cnt = 0, False, 0
env.env.check_success = lambda: False
env.env.robot = Mock()
env._plan = lambda t: ('left', 2, np.zeros((2,6)), np.zeros((2,6)), None)
env._feedback = lambda t: {'target_reached': env.steps >= 262}
adapter.execute([{'action': {'completion': 'target_reached'}}], ActionContext('arm'))
rows = [json.loads(s) for s in Path('motion.jsonl').read_text().splitlines()]
assert [r['step'] for r in rows if r['event']=='feedback' and r['action']=='arm'] == [252, 262]
assert status(Path.cwd())['judgment']['success'] is False
assert status(Path.cwd())['judgment']['completion'] == 'target_reached'
# Stop is observable even while the simulated worker is busy on a long plan.
from rap.adapters.robotwin.sim_watch import request_stop
env.env.scene.step.side_effect = lambda: request_stop(Path.cwd()) if env.steps == 264 else None
try:
    adapter.execute([{'action': {'completion': 'target_reached'}}], ActionContext('cut'))
except RuntimeError as exc:
    assert "episode stopped" in str(exc)
else:
    raise AssertionError('continued after stop')
assert env.steps == 265
assert status(Path.cwd())['judgment'] is None
assert status(Path.cwd())['stop_cause'] == 'operator'
wrong = Worker(spec)
wrong.state['seed'] += 1
try:
    RobotwinAdapter(wrong)
except ValueError:
    pass
else:
    raise AssertionError('accepted a different seed')
"""

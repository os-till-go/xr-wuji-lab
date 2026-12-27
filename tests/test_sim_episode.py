import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from google.protobuf.json_format import MessageToDict

import sim_episode as sim


def state():
    return {arm: dict(end_pose=[.1,.2,.3,0,0,0,1]) for arm in ("left", "right")}


class TestEpisode(unittest.TestCase):
    def test_native_judge_wins_over_write_status(self):
        async def scenario(status, step):
            timeline = iter([dict(episode_id="0",physics_step=n,done=False,success=False)
                             for n in [0,step]])
            adapter = SimpleNamespace(get_env_state=lambda **kw: next(timeline))

            async def write(requests, timeout):
                yield sim.pb.OperationStatus(status=status)

            def decide(*args):
                return dict(operation="grip",arm="left",opening=.4)

            with TemporaryDirectory() as directory, patch("sim_episode.observe", return_value=(b"",state())):
                root = Path(directory)
                client = SimpleNamespace(write=write)
                return await sim.play(client, adapter, decide, root, 1)

        result = asyncio.run(scenario("succeeded",150))
        self.assertFalse(result["success"])
        self.assertFalse(result["done"])
        with self.assertRaisesRegex(RuntimeError, "physics"):
            asyncio.run(scenario("succeeded",0))
        self.assertEqual(asyncio.run(scenario("failed",0))["physics_step"],0)

    def test_private_worker_uses_own_source(self):
        from sim_budget import private_adapter
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            cls = private_adapter(sim.RAP / "rap", folder)
            self.assertEqual(Path(cls.launch.__globals__["__file__"]).parents[3], folder)
            self.assertIsNot(cls, sim.RobotwinAdapter)

    def test_pose(self):
        arms = state()
        cmd = sim.target(dict(operation="translate",arm="right",delta=[0,0,.01]),arms)
        self.assertEqual(cmd.instance_id, "arm.right")
        self.assertEqual(MessageToDict(cmd.values)["target_pose"], [.1,.2,.31,0,0,0,1])
        self.assertEqual(arms, state())

    def test_reject(self):
        for delta in ([0,0,0], [0,0,.151], [True,0,0], [0,0,float('nan')], [0,1]):
            with self.assertRaises(ValueError):
                sim.target(dict(operation="translate",arm="right",delta=delta),state())
        for opening in (-.01, 1.01, False, float("nan")):
            with self.assertRaises(ValueError):
                sim.target(dict(operation="grip",arm="left",opening=opening),state())

    def test_no_resend(self):
        async def run():
            initial = dict(episode_id="0",physics_step=0,done=False)
            adapter = SimpleNamespace(get_env_state=lambda **kw:initial)
            writes = []

            async def write(requests, timeout):
                writes.extend(requests)
                raise TimeoutError
                yield

            def decide(*args):
                return dict(operation="grip",arm="right",opening=.2)

            with TemporaryDirectory() as directory, patch("sim_episode.observe", return_value=(b"",state())):
                root = Path(directory)
                client = SimpleNamespace(write=write)
                with self.assertRaises(TimeoutError):
                    await sim.play(client,adapter,decide,root,6)
                self.assertEqual(len(writes),1)
                self.assertTrue((root/"0-write-intent.json").exists())
                with self.assertRaises(FileExistsError):
                    await sim.play(client,adapter,decide,root,6)
                self.assertEqual(len(writes),1)

        asyncio.run(run())

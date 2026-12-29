"""CPU-only regression tests for XR policy -> RoboTwin command construction."""
import asyncio
import copy
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from google.protobuf.json_format import MessageToDict
from jsonschema import Draft202012Validator

import lab
import motion_probe
import sim_episode as sim
from sim_budget import monitor, private_adapter, stage
from test_sorting import Worker
from xr_tcp import POLICY, Snapshot, check_observation, lift_target


class TCP(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.spec = lab.select('B01')
        self.worker = Worker(self.spec)
        self.worker.state['episode_id'] = '17'
        for state in self.worker.arms.values():
            state.update(episode_id='17', simulation_step=0)

    def session(self, test, *, original=False):
        cls = sim.RobotwinAdapter if original else private_adapter(lab.RAP/'rap', self.base/'src')
        with patch.dict(os.environ, ROBOTWIN_PLANNER=''), patch.object(
                sim.RobotwinAdapter, 'launch', return_value=cls(self.worker)):
            return asyncio.run(sim.session('root', 'python', self.base/'one', self.spec, test,
                                           device='cpu', curobo_budget=False))

    def test_original_rejects_move_and_mixed_clock(self):
        async def original(client, adapter, obs):
            view = Snapshot(await client.describe(timeout=5), obs[1])
            with self.assertRaisesRegex(ValueError, 'paired tcp_pose'):
                runpy.run_path(str(POLICY))['move_to'](view, 'left', [0, 0, .31],
                                                       expected_episode_id='17')
            with self.assertRaisesRegex(ValueError, 'clocks'):
                await check_observation(client, obs[1])
        self.session(original, original=True)
        self.assertEqual(self.worker.state['physics_step'], 0)

    def test_both_arms_and_schema(self):
        async def paired(client, adapter, obs):
            desc = await client.describe(timeout=5)
            view = Snapshot(desc, obs[1])
            for side in ('left', 'right'):
                arm = 'arm.' + side
                self.assertEqual(view.caps[arm, 'state']['semantics']['joint_unit'], 'rad')
                self.assertEqual(view.caps[arm, 'move_joints']['semantics']['position_unit'], 'rad')
                cmd = lift_target(desc, obs[1], side, '17', 0)
                self.assertEqual(cmd.instance_id, arm)
                vals = MessageToDict(cmd.values)
                self.assertEqual(vals['target_pose'], [0., 0., .31, 0., 0., 0., 1.])
                self.assertEqual(set(vals), {'completion', 'target_pose'})
            self.assertEqual((await check_observation(client, obs[1]))['cameras'], 3)
        self.session(paired)
        self.assertEqual(self.worker.state['physics_step'], 0)

    def test_mismatch_blocks_before_dispatch(self):
        async def reject(client, adapter, obs):
            desc = await client.describe(timeout=5)
            for change in [dict(episode_id='0'), dict(simulation_step=1),
                           dict(reference_frame='base'), dict(end_pose=[0.] * 7)]:
                arms = copy.deepcopy(obs[1])
                arms['right'].update(change)
                with self.assertRaises(ValueError):
                    lift_target(desc, arms, 'right', '17', 0)
            next(c for c in desc.capabilities if c.instance_id == 'arm.right'
                 and c.capability == 'move_eef').semantics['tool_reference'] = 'flange'
            with self.assertRaisesRegex(ValueError, 'semantics'):
                lift_target(desc, obs[1], 'right', '17', 0)
        self.session(reject)
        self.assertEqual(self.worker.state['physics_step'], 0)

    def test_policy_options_against_actual_robotwin_input(self):
        async def previews(client, adapter, obs):
            view = Snapshot(await client.describe(timeout=5), obs[1])
            move_to = runpy.run_path(str(POLICY))['move_to']
            for side in ('left', 'right'):
                schema = view.caps['arm.' + side, 'move_eef']['input']
                validator = Draft202012Validator(schema)
                for options in ({}, {'position_tolerance_m': .001}, {'orientation_tolerance_rad': .02},
                                {'speed_scale': .5}, {'path': 'line'}, {'gripper': .4}):
                    cmd, _ = move_to(view, side, [0, 0, .31], expected_episode_id='17',
                                     confirm_motion=False, **options)
                    for key, val in options.items():
                        self.assertEqual(cmd['action'][key], val)
                    errors = list(validator.iter_errors(cmd['action']))
                    if not options or 'gripper' in options:
                        self.assertEqual(errors, [])
                    else:
                        self.assertTrue(any(e.validator == 'additionalProperties' and
                                            next(iter(options)) in e.message for e in errors), errors)
        self.session(previews)
        self.assertEqual(self.worker.state['physics_step'], 0)

    def test_single_diagnostic_write(self):
        async def perform(client, adapter, obs):
            options = SimpleNamespace(mode='lift', arm='left', planner='mplib_RRT',
                                      reference=None, xr_helper=True)
            result = await motion_probe.probe(client, adapter, obs, options,
                                              self.spec, self.base/'one')
            self.assertTrue(result['passed'])
            self.assertEqual(result['builder'], 'xr.move_to')
            for phase in ('before', 'after'):
                path = self.base / 'one' / f'observation-{phase}.json'
                report = json.loads(path.read_text())
                self.assertTrue(report['passed'])
                self.assertEqual(len(report['views']), 3)
        self.session(perform)
        self.assertEqual(self.worker.state['steps'], 1)

    def test_failed_post_read_preserves_receipt_without_retry(self):
        async def perform(client, adapter, obs):
            options = SimpleNamespace(mode='lift', arm='left', planner='mplib_RRT',
                                      reference=None, xr_helper=True)
            out = self.base / 'one'
            with patch('xr_tcp.check_observation', side_effect=[{}, ValueError('skew')]):
                with self.assertRaisesRegex(ValueError, 'skew'):
                    await motion_probe.probe(client, adapter, obs, options, self.spec, out)
            self.assertTrue((out / 'receipts.json').is_file())
            self.assertFalse(json.loads((out / 'observation-after.json').read_text())['passed'])
        self.session(perform)
        self.assertEqual(self.worker.state['steps'], 1)

    def test_monitored_snapshot_keeps_native_episode(self):
        root = stage(lab.RAP/'rap', self.base/'runtime')
        monitor(root, 30, episode_s=1200, require_platform=True)
        code = """
from rap.adapters.robotwin.worker import Env
env = Env.__new__(Env)
env.episode_num, env.steps = 23, 456
env.state = lambda side: {'arm': {'gripper': .5}}
snapshot = env.snapshot(['left', 'right'], {})
assert all(x == dict(gripper=.5, episode_id='23', simulation_step=456)
           for x in snapshot['arms'].values())
"""
        subprocess.run([sys.executable, '-c', code], cwd=self.base, check=True,
                       env=dict(os.environ, PYTHONPATH=str(root)), timeout=30)

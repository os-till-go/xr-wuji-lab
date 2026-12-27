"""CPU-only checks using the actual RAP robotwin adapter and a deterministic worker."""
import asyncio
import base64
import copy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
import cases
import motion_probe as mp
import sim_episode as sim


class Worker:
    def __init__(self, spec):
        self.info = dict(task=spec['task'], joint_names={k: list('abcdef') for k in ['left', 'right']})
        self.state = dict(task=spec['task'], episode_id='0', seed=spec['seed'], steps=0,
                          step_limit=spec['step_limit'], physics_step=0, simulation_step=0,
                          done=False, success=False, instruction='')
        self.arms = {k: dict(joints_pos=[0.]*6, end_pose=[0.,0.,.3,0.,0.,0.,1.],
                             reference_frame="world", gripper=1.) for k in ['left','right']}
        image = BytesIO()
        Image.new('RGB', (4, 3)).save(image, 'PNG')
        self.png = base64.b64encode(image.getvalue()).decode()

    def call(self, op, **args):
        if op == 'intrinsics':
            return dict(camera_id=args['camera'], width=4, height=3,
                        intrinsic_cv=[[10,0,2],[0,10,1],[0,0,1]])
        if op == 'snapshot':
            return dict(arms=copy.deepcopy(self.arms), timestamp_unix_ns=time.time_ns(),
                        cameras={cam: dict(rgb=self.png) for cam in args['cameras']})
        if op in ('env_state', 'stop'):
            return dict(self.state)
        if op == 'plan':
            return dict(episode_id='0', planned_steps=10)
        if op == 'execute':
            item, = args['targets']
            arm, act = self.arms[item['instance_id']], item['action']
            if 'target_pose' in act:
                arm['end_pose'] = act['target_pose']
            else:
                arm['joints_pos'] = act['positions']
            self.state.update(steps=1, physics_step=10, simulation_step=10)
            return dict(executed_steps=10, executed_duration_s=.04, episode_id='0',
                        episode_success=False, completion='target_reached',
                        convergence_checked=True, target_reached=True)
        raise AssertionError(op)

    def close(self):
        pass


class Sorting(unittest.TestCase):
    def test_table_and_manual_compatibility(self):
        self.assertEqual(cases.select()['case'], 'B01')
        self.assertEqual(len(cases.cases()), 10)
        for name, spec in cases.cases().items():
            self.assertEqual(spec['config'], 'demo_randomized')
            self.assertEqual(spec['step_limit'], 1200 if name.startswith('B') else 800)
            self.assertEqual(cases.select(task=spec['task'], seed=spec['seed']), spec)
        self.assertEqual(cases.select('C02')['seed'], 100002)
        self.assertEqual(cases.select(task='beat_block_hammer')['config'], 'demo_clean')
        with self.assertRaises(ValueError):
            cases.select('B01', seed=0)
        with self.assertRaises(ValueError):
            cases.select('B00')

    def test_reset_guard(self):
        spec = cases.select()
        state = Worker(spec).state
        cases.verify_start(spec, state)
        for key, value in [('task','other'), ('step_limit',800), ('seed',0),
                           ('instruction','other'), ('physics_step',1), ('done',True)]:
            with self.assertRaises(ValueError):
                cases.verify_start(spec, dict(state, **{key:value}))

    def test_reference_guard(self):
        spec = cases.select()
        reset = dict(reset_camera_rgb_sha256=dict(head='a', left_wrist='b', right_wrist='c'))
        ref = dict(**reset, actual_seed=spec['seed'], step_lim_actual=1200,
                   instruction_sha256=spec['instruction_sha256'])
        mp.check_reference(spec, reset, ref)
        for key in ref:
            with self.assertRaises(ValueError):
                mp.check_reference(spec, reset, dict(ref, **{key:None}))

    def test_diagnostics_via_rap(self):
        spec = cases.select()
        with TemporaryDirectory() as tmp:
            for mode in ['reset','joint','lift']:
                out = Path(tmp) / mode
                args = SimpleNamespace(mode=mode, case='B01', arm='right',
                                       planner='mplib_RRT', reference=None)
                worker = Worker(spec)

                async def operation(client, adapter, obs):
                    return await mp.probe(client, adapter, obs, args, spec, out)

                with patch.object(sim.RobotwinAdapter, 'launch', return_value=sim.RobotwinAdapter(worker)):
                    result = asyncio.run(sim.session('root', 'python', out, spec, operation,
                                                     device='cpu', curobo_budget=False))
                self.assertTrue(result['passed'], result)
                self.assertEqual(len(list(out.glob('reset-*.png'))), 3)
                self.assertEqual(worker.state['steps'], int(mode != 'reset'))
                self.assertFalse(worker.state['success'])

    def test_callback_receives_instruction(self):
        spec = cases.select('C01')
        seen = []

        def decide(png, arms, history, *, instruction):
            seen.append(instruction)
            return dict(arm='right', operation='translate', delta=[0.,0.,.01])

        with TemporaryDirectory() as tmp, patch.object(
                sim.RobotwinAdapter, 'launch', return_value=sim.RobotwinAdapter(Worker(spec))) as launch:
            out = Path(tmp) / 'can'
            status = asyncio.run(sim.run('root', 'python', out, decide, case='C01',
                                         limit=1, pass_instruction=True))
            self.assertEqual(seen, [spec['instruction']])
            self.assertEqual(launch.call_args.kwargs['task'], 'place_cans_plasticbox')
            self.assertEqual(status['physics_step'], 10)
            self.assertEqual(json.loads((out/'intent.json').read_text())['case'], 'C01')

    def test_replay_same_reset_only(self):
        spec = cases.select()
        args = SimpleNamespace(mode='replay', case='B01', arm='right',
                               planner='mplib_RRT', reference=None)
        with TemporaryDirectory() as tmp:
            previous = Path(tmp) / 'initial'
            args.from_run = previous
            with patch.object(sim.RobotwinAdapter, 'launch', return_value=sim.RobotwinAdapter(Worker(spec))):
                asyncio.run(sim.run('root', 'python', previous, lambda *_: dict(
                    arm='right', operation='translate', delta=[0.,0.,.01]), limit=1))

            async def operation(client, adapter, obs):
                return await mp.probe(client, adapter, obs, args, spec, out)

            for changed in [False, True]:
                out = Path(tmp) / str(changed)
                worker = Worker(spec)
                if changed:
                    worker.arms['right']['end_pose'][1] += .1
                with patch.object(sim.RobotwinAdapter, 'launch', return_value=sim.RobotwinAdapter(worker)):
                    run = sim.session('root', 'python', out, spec, operation, device='cpu', curobo_budget=False)
                    if changed:
                        with self.assertRaisesRegex(ValueError, 'same case'):
                            asyncio.run(run)
                        self.assertEqual(worker.state['steps'], 0)
                    else:
                        self.assertTrue(asyncio.run(run)['passed'])

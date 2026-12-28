"""Native arrival evidence must satisfy the pinned XR rollout classifier."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import lab
from sim_budget import stage


class Feedback(unittest.TestCase):
    def test_pinned_rollout_classifier(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            root = stage(lab.RAP / "rap", path / "runtime")
            classifier = lab.XR / "xr-cerebellum/cerebellum/robot_mcp/src/robot_toolset_mcp/rollout_profile.py"
            subprocess.run([sys.executable, "-c", CASES, str(classifier)], cwd=path, check=True,
                           env=dict(os.environ, PYTHONPATH=str(root)),
                           timeout=45)


CASES = """
from rap.adapters.robotwin.worker import Env
# Compile the exact pinned pure function without unrelated YAML/MCP imports.
import ast, math, sys
from pathlib import Path
source = Path(sys.argv[1]).read_text(encoding='utf8')
tree = ast.parse(source)
node, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name=='decision_feedback']
namespace = {'math': math}
exec(compile(ast.Module(body=[node],type_ignores=[]), sys.argv[1], 'exec'), namespace)
decision_feedback = namespace['decision_feedback']

env = Env.__new__(Env)
arm = dict(end_pose=[0,0,.3,0,0,0,1], joints_pos=[0]*6, gripper=.4)
env.state = lambda side: {'arm': arm}

def facts(result, ok=True):
    return decision_feedback(dict(ok=ok, executed=True, status='succeeded' if ok else 'failed',
        result=dict(result, executed_steps=943, completion='target_reached' if ok else 'not_reached')))

# The observed compatibility failure: aggregate native target reached, missing
# arrival fields on individual feedback entries.
legacy = dict(feedback={'left':dict(arm)}, target_reached=True)
assert facts(legacy)['kind']=='outcome_unknown'
pose = dict(instance_id='left', action={'target_pose': [0,0,.3005,0,0,0,1]})
r = env._feedback([pose])
assert r['target_reached'] and r['feedback']['left']['arm_reached'] is True
assert facts(r)['kind']=='arrival_confirmed'
assert facts(r)['interaction']=='unverified'
assert 'arm_reached' not in arm and 'reached' not in arm
far = dict(instance_id='right', action={'target_pose':[0,0,.32,0,0,0,1]})
r = env._feedback([pose,far])
assert not r['target_reached']
assert r['feedback']['left']['reached'] and r['feedback']['right']['reached'] is False
assert facts(r, False)['kind']=='arrival_miss'
assert facts(r, False)['arm_reached'] is False
# A grasp cannot be inferred from gripper convergence. A gripper-only request
# carries no fabricated arm arrival and can still report its target arrival.
grip = dict(instance_id='left.gripper', action={'positions':[.4]})
r = env._feedback([grip])
assert r['feedback']['left']['gripper_reached'] is True
assert 'arm_reached' not in r['feedback']['left']
assert facts(r)['kind']=='arrival_confirmed'
assert facts(r)['interaction']=='unverified'
miss = dict(instance_id='left.gripper', action={'positions':[.9]})
r = env._feedback([pose,miss])
f = r['feedback']['left']
assert f['arm_reached'] is True and f['gripper_reached'] is False and f['reached'] is False
assert 'position_error_m' in f and 'gripper_error' in f
assert not r['target_reached']
assert facts(r, False)['kind']=='arrival_miss'
j = dict(instance_id='right', action={'positions':[.02]*6})
r = env._feedback([j])
assert r['feedback']['right']['arm_reached'] is False
assert r['feedback']['right']['joint_error_rad']>.01
"""

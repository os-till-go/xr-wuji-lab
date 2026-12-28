"""Exercise the pinned XR move_to builder against a private RAP snapshot.

This module never opens an endpoint or dispatches an action. The caller is
motion_probe's isolated RoboTwin session, which owns the single diagnostic write.
"""
import math
import runpy

from google.protobuf.json_format import MessageToDict

from lab import XR
from rap.model import struct
from rap.protocol import rap_pb2 as pb

POLICY = XR / 'xr-cerebellum/cerebellum/robot_mcp/src/robot_toolset_mcp/policy_motion.py'


class Snapshot:
    """Read-only subset of the XR policy API. Capture its output before Write."""
    def __init__(self, description, arms):
        self.description = MessageToDict(description, preserving_proto_field_name=True)
        self.caps = {(c['instance_id'], c['capability']): c for c in self.description['capabilities']}
        self.arms = {'arm.' + arm: state for arm, state in arms.items()}

    def robot_describe(self, *, section, offset, instance_id=None, capability=None):
        if offset != 0:
            raise ValueError('unexpected paginated fixture')
        if section == 'devices':
            return {'data': self.description['devices']}
        return {'data': self.caps[instance_id, capability][section]}

    def robot_get_obs(self, *, targets):
        target, = targets
        if target['capability'] != 'state':
            raise ValueError('expected arm state')
        return {'samples': [dict(target=target, values=self.arms[target['instance_id']])]}

    def execute_action(self, *, batches, confirm_motion, expected_episode_id):
        if confirm_motion:
            raise ValueError('builder can only capture a preview')
        batch, = batches
        target, = batch
        return target, expected_episode_id


def lift_target(description, arms, side, episode, step):
    """Construct exactly one 1 cm world-z lift using XR's native fallback."""
    if side not in ('left', 'right') or not isinstance(episode, str) or not episode:
        raise ValueError('invalid arm or episode')
    view = Snapshot(description, arms)
    arm = 'arm.' + side
    state = arms[side]
    if (state.get('reference_frame') != 'world' or state.get('simulation_step') != step
            or state.get('episode_id') != episode):
        raise ValueError('stale or unrelated measurement')
    for field in ('state', 'move_eef'):
        sem = view.caps[arm, field]['semantics']
        if (sem.get('tool_reference'), sem.get('reference_frame'), sem.get('position_unit'),
                sem.get('pose_format')) != ('grasp_center', 'world', 'm', 'xyz_xyzw'):
            raise ValueError('unexpected TCP semantics')
    pose = state['end_pose']
    if (len(pose) != 7 or not all(math.isfinite(x) for x in pose)
            or abs(math.hypot(*pose[3:]) - 1) > .01):
        raise ValueError('invalid measured pose')
    xyz = [pose[0], pose[1], pose[2] + .01]
    target, seen = runpy.run_path(str(POLICY))['move_to'](
        view, side, xyz, expected_episode_id=episode, confirm_motion=False)
    expected = dict(target_pose=xyz + pose[3:], completion='target_reached')
    if seen != episode or target != dict(instance_id=arm, capability='move_eef', action=expected):
        raise ValueError('unexpected XR target or episode')
    return pb.WriteTarget(instance_id=arm, capability='move_eef', values=struct(target['action']))


async def check_observation(client, arms):
    """Test the combined robot state and three cameras without changing timestamps."""
    keys = [('robot', 'state')] + [('camera.' + name, 'rgb')
                                   for name in ('front', 'left_wrist', 'right_wrist')]
    req = pb.ReadRequest(targets=[pb.TargetRef(instance_id=i, capability=c) for i, c in keys])
    stream = client.read(req, timeout=30)
    try:
        frame = await stream.read()
    finally:
        stream.cancel()
    samples = {(s.target.instance_id, s.target.capability): s for s in frame.samples}
    if len(frame.samples) != len(keys) or set(samples) != set(keys):
        raise ValueError('incomplete combined observation')
    for key in keys[1:]:
        if not samples[key].data.startswith(b'\x89PNG'):
            raise ValueError('invalid camera sample')
    members = MessageToDict(samples[keys[0]].values)['members']
    measured = {m['target']['instance_id']: m['values'] for m in members}
    if any(measured.get('arm.' + name) != arms[name] for name in ('left', 'right')):
        raise ValueError('arm state changed during initial observation')
    clocks = {s.clock_id for s in frame.samples} | {m['clock_id'] for m in members}
    stamps = [s.timestamp_unix_ns for s in frame.samples] + [int(m['timestamp_unix_ns']) for m in members]
    skew_ms = (max(stamps) - min(stamps)) / 1e6
    if clocks != {'runtime:unix'} or min(stamps) <= 0 or max(skew_ms, frame.skew_ms) > 100:
        raise ValueError('incompatible clocks or excessive skew')
    return dict(clock='runtime:unix', skew_ms=skew_ms, cameras=3)

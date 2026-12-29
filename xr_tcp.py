"""Exercise the pinned XR move_to builder against a private RAP snapshot.

This module never opens an endpoint or dispatches an action. The caller is
motion_probe's isolated RoboTwin session, which owns the single diagnostic write.
"""
from io import BytesIO
import math
import runpy

from google.protobuf.json_format import MessageToDict
from PIL import Image

from lab import XR

POLICY = XR / 'xr-cerebellum/cerebellum/robot_mcp/src/robot_toolset_mcp/policy_motion.py'
OBS_KEYS = [('robot', 'state')] + [('camera.' + name, 'rgb')
                                  for name in ('front', 'left_wrist', 'right_wrist')]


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
    check_lift_preview(target, seen, arm, episode, xyz + pose[3:])
    from rap.model import struct
    from rap.protocol import rap_pb2 as pb
    return pb.WriteTarget(instance_id=arm, capability='move_eef', values=struct(target['action']))


def check_lift_preview(target, seen, arm, episode, expected_pose):
    """Only the diagnostic lift is allowed here. Never drop extra tool options."""
    expected = dict(target_pose=expected_pose, completion='target_reached')
    if isinstance(target, dict) and isinstance(target.get('action'), dict):
        extra = target['action'].keys() - expected.keys()
        if extra:
            raise ValueError(f'unexpected XR lift action fields: {sorted(extra)}')
    if seen != episode or target != dict(instance_id=arm, capability='move_eef', action=expected):
        raise ValueError('unexpected XR target or episode')


async def check_observation(client, arms):
    """Test the combined robot state and three cameras without changing timestamps."""
    from rap.protocol import rap_pb2 as pb
    req = pb.ReadRequest(targets=[pb.TargetRef(instance_id=i, capability=c) for i, c in OBS_KEYS])
    stream = client.read(req, timeout=30)
    try:
        frame = await stream.read()
    finally:
        stream.cancel()
    return inspect_observation(frame, arms)


def inspect_observation(frame, arms):
    """Inspect a captured combined read independently of the RAP connection."""
    samples = {(s.target.instance_id, s.target.capability): s for s in frame.samples}
    if len(frame.samples) != len(OBS_KEYS) or set(samples) != set(OBS_KEYS):
        raise ValueError('incomplete combined observation')
    robot = samples[OBS_KEYS[0]]
    members = MessageToDict(robot.values)['members']
    for side in ('left', 'right'):
        states = [m['values'] for m in members if m['target']['instance_id'] == 'arm.' + side]
        if states != [arms[side]]:
            raise ValueError(f'missing, duplicate or changed arm state: {side}')

    sources = [(s.target.instance_id, s.clock_id, s.timestamp_unix_ns) for s in frame.samples]
    sources.extend((m['target']['instance_id'], m['clock_id'], m['timestamp_unix_ns'])
                   for m in members)
    stamps = []
    for name, clock, stamp in sources:
        if clock != 'runtime:unix':
            raise ValueError(f'incompatible clocks: {name} uses {clock}')
        if isinstance(stamp, str) and stamp.isdecimal():
            stamp = int(stamp)
        if isinstance(stamp, float) and stamp.is_integer():
            stamp = int(stamp)
        if type(stamp) is not int or stamp <= 0:
            raise ValueError(f'invalid timestamp: {name}')
        stamps.append(stamp)
    skew_ms = (max(stamps) - min(stamps)) / 1e6
    if not 0 <= frame.skew_ms <= 100 or skew_ms > 100:
        raise ValueError(f'invalid observation skew (ms): samples={skew_ms}, reported={frame.skew_ms}')

    views = {}
    for key in OBS_KEYS[1:]:
        sample = samples[key]
        try:
            with Image.open(BytesIO(sample.data), formats=['PNG']) as image:
                image.load()
                size = list(image.size)
        except (OSError, ValueError, SyntaxError) as exc:
            raise ValueError(f'no decodable PNG pixels: {key[0]} ({len(sample.data)} bytes)') from exc
        views[key[0]] = dict(size=size, png_bytes=len(sample.data),
                             offset_ms=(sample.timestamp_unix_ns - robot.timestamp_unix_ns) / 1e6)
    return dict(clock='runtime:unix', skew_ms=skew_ms, reported_skew_ms=frame.skew_ms,
                cameras=len(views), views=views)

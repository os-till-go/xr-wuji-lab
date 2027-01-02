"""Join locally adjacent measured arm poses from this episode's traversed path."""
from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ReturnPath:
    rows: list
    joints: np.ndarray
    xyz: np.ndarray


MAX_JOINT = 0.12
MAX_TCP = 0.04
JOIN_JOINT = 0.075
JOIN_TCP = 0.025
PASSIVE_TCP = 0.035
PASSIVE_JOINT = 0.14
PASSIVE_OPEN = 0.10
FLOOR_TOL = 0.003
OPEN_ROWS = 3
SETTLE_ROWS = 2


def path(trail, side, first, last):
    """Find a path of short measured intervals or overlapping poses, above the open anchor."""
    passive = "right" if side == "left" else "left"
    # Include the immediately preceding open approach to the anchor. Exclude the
    # earlier episode or any segment interrupted by closure.
    earliest = first
    while (earliest > max(0, first - 32) and earliest - 1 in trail
            and trail[earliest - 1][side]["gripper"] >= 0.80):
        earliest -= 1
    rows = np.arange(earliest, last + 1)
    goal = first - earliest
    if last <= first or any(i not in trail for i in rows):
        raise ValueError("incomplete same-episode measured path")
    poses = [trail[i] for i in rows]
    q = np.array([s[side]["joints_pos"] for s in poses])
    xyz = np.array([s[side]["end_pose"][:3] for s in poses])
    other_q = np.array([s[passive]["joints_pos"] for s in poses])
    other_xyz = np.array([s[passive]["end_pose"][:3] for s in poses])
    other_open = np.array([s[passive]["gripper"] for s in poses])
    if any(not np.isfinite(x).all() for x in (q, xyz, other_q, other_xyz, other_open)):
        raise ValueError("invalid measured path")
    valid = ((xyz[:, 2] >= xyz[goal, 2] - FLOOR_TOL)
             & (np.linalg.norm(other_xyz - other_xyz[-1], axis=1) <= PASSIVE_TCP)
             & (np.max(abs(other_q - other_q[-1]), axis=1) <= PASSIVE_JOINT)
             & (abs(other_open - other_open[-1]) <= PASSIVE_OPEN))
    if not valid[goal] or not valid[-1]:
        raise ValueError("measured route endpoints outside height or passive-arm bounds")
    # An interval may skip at most four native samples. All intermediate samples must
    # also satisfy the height and passive-arm bounds and stay near the interpolated path.
    def connected(i, j):
        lo, hi = sorted((i, j))
        if hi - lo > 4:
            return False
        u = np.linspace(0., 1., hi - lo + 1)[:, None]
        return (valid[lo:hi+1].all()
                and np.linalg.norm(xyz[lo:hi+1] - (xyz[lo]+u*(xyz[hi]-xyz[lo])), axis=1).max() <= 0.01
                and np.max(abs(q[lo:hi+1] - (q[lo]+u*(q[hi]-q[lo])))) <= 0.03)
    start = len(rows) - 1
    pending = deque([start])
    parents = {start: None}
    while pending:
        i = pending.popleft()
        if i == goal:
            break
        d = np.linalg.norm(xyz - xyz[i], axis=1)
        a = np.max(abs(q - q[i]), axis=1)
        candidates = np.flatnonzero(valid & (d <= MAX_TCP) & (a <= MAX_JOINT))
        for j in candidates:
            if j in parents:
                continue
            if (d[j] <= JOIN_TCP and a[j] <= JOIN_JOINT) or connected(i, j):
                parents[j] = i
                pending.append(j)
    if goal not in parents:
        raise ValueError("no continuous measured route to the open anchor")
    indices = [goal]
    while indices[-1] != start:
        indices.append(parents[indices[-1]])
    indices.reverse()
    if len(indices) - 1 + OPEN_ROWS + SETTLE_ROWS > 32:
        raise ValueError("measured route exceeds one native action block")
    return ReturnPath(rows=rows[indices].tolist(), joints=q[indices], xyz=xyz[indices])

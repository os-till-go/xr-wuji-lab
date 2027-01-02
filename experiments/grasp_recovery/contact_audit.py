"""Read-only, development-only physics evidence for one RoboTwin restaging dispatch."""
from contextlib import contextmanager
import json
import math

import numpy as np

from experiments.phase2.robotwin_probe import OBJECTS, SIDES


TASK_CASE = {"blocks_ranking_rgb": "B01", "place_cans_plasticbox": "C01"}
LIMITS = {"object_m": .002, "object_deg": 2., "passive_joint_rad": .02,
          "passive_tcp_m": .005, "passive_tcp_deg": 2., "passive_gripper": .03}


def robot_links(robot):
    """Classify links by their nearest actuated arm ancestor, including fixed fingertips."""
    owners = {}
    entities = [getattr(robot, side + "_entity") for side in SIDES]
    for side in SIDES:
        joints = getattr(robot, side + "_arm_joints")
        fingers = getattr(robot, side + "_gripper")
        for joint in list(joints) + [finger[0] for finger in fingers]:
            owners[joint.child_link.entity.per_scene_id] = side
    labels = {}
    for articulation in entities:
        for link in articulation.get_links():
            ancestor = link
            group = "base"
            while ancestor is not None:
                owner = owners.get(ancestor.entity.per_scene_id)
                if owner:
                    group = owner
                    break
                if ancestor.joint is not None and str(ancestor.joint.type) not in ("fixed", "undefined"):
                    group = "aux"
                ancestor = ancestor.parent
            entity = link.entity
            labels[entity.per_scene_id] = f"{group}/{entity.name}#{entity.per_scene_id}"
    return labels


def contacts(scene, links, objects, table):
    labels = {**links, **{obj.actor.per_scene_id: "object/" + name for name, obj in objects.items()},
              table.per_scene_id: "table"}
    pairs = {}
    for item in scene.get_contacts():
        entities = [body.entity for body in item.bodies]
        if not item.points or not any(e.per_scene_id in links for e in entities):
            continue
        key = tuple(sorted(labels.get(e.per_scene_id, f"scene/{e.name}#{e.per_scene_id}") for e in entities))
        data = pairs.setdefault(key, dict(pair=key, points=0, impulse_ns=0., min_separation_m=None))
        for point in item.points:
            sep = float(point.separation)
            data["points"] += 1
            data["impulse_ns"] += math.hypot(*point.impulse)
            prev = data["min_separation_m"]
            data["min_separation_m"] = sep if prev is None else min(prev, sep)
    return [pairs[key] for key in sorted(pairs)]


@contextmanager
def record(worker, folder, side="left"):
    if side not in SIDES:
        raise ValueError("unknown active side")
    env, scene = worker.env, worker.env.scene
    objects = {name: getattr(env, name) for name in OBJECTS[TASK_CASE[worker.task]]}
    links = robot_links(env.robot)
    step = worker.steps
    with (folder / "skill-physics.jsonl").open("x") as stream:
        def sample():
            poses = {}
            for name, obj in objects.items():
                pose = obj.get_pose()
                poses[name] = [*map(float, pose.p), *map(float, pose.q)]
            data = dict(step=step, row=env.take_action_cnt, side=side, objects=poses,
                        arms={s: worker.state(s)["arm"] for s in SIDES},
                        contacts=contacts(scene, links, objects, env.table))
            print(json.dumps(data, allow_nan=False), file=stream, flush=True)

        class ObservedScene:
            def __getattr__(self, name):
                return getattr(scene, name)

            def step(self):
                nonlocal step
                scene.step()
                step += 1
                sample()

        sample()
        env.scene = ObservedScene()
        try:
            yield
        finally:
            env.scene = scene


def pose_drift(reference, value):
    a, b = np.asarray(reference, dtype=float), np.asarray(value, dtype=float)
    if a.shape != (7,) or b.shape != (7,) or not np.isfinite([a, b]).all():
        raise ValueError("invalid pose")
    norms = np.linalg.norm([a[3:], b[3:]], axis=1)
    if any(abs(norm - 1.) > .001 for norm in norms):
        raise ValueError("nonunit orientation")
    dot = min(1., abs(float(a[3:] @ b[3:])) / np.prod(norms))
    return float(np.linalg.norm(a[:3] - b[:3])), math.degrees(2 * math.acos(dot))


def contact_sets(records):
    reported, loads, blocking = set(), set(), set()
    for r in records:
        pair = tuple(r["pair"])
        size, impulse, minimum = r["points"], r["impulse_ns"], r["min_separation_m"]
        if (len(pair) != 2 or pair in reported or tuple(sorted(pair)) != pair or type(size) is not int
                or size < 1 or not math.isfinite(impulse) or impulse < 0 or not math.isfinite(minimum)):
            raise ValueError("invalid contact evidence")
        reported.add(pair)
        if impulse <= 1e-9 and minimum > 0:
            continue
        loads.add(pair)
        kinds = [v.split("/")[0] for v in pair]
        if any(k in (*SIDES, "aux") for k in kinds):
            # Existing contacts between links of the same hand can be mechanical preload.
            if kinds[0] != kinds[1] or kinds[0] == "aux":
                blocking.add(pair)
    return reported, loads, blocking


def audit(folder, side="left"):
    if side not in SIDES:
        raise ValueError("unknown active side")
    with (folder / "skill-physics.jsonl").open() as f:
        samples = [json.loads(line) for line in f]
    with (folder / "skill.jsonl").open() as f:
        moves = [json.loads(line) for line in f]
    if len(samples) < 2 or not moves:
        raise ValueError("missing skill or physics evidence")
    start, end = samples[0], samples[-1]
    expected = [(step, r["env"]["steps"]) for r in moves for step, _ in r["checks"]]
    if (expected != [(s["step"], s["row"]) for s in samples[1:]]
            or [s["step"] for s in samples] != list(range(start["step"], end["step"]+1))
            or [r["env"]["steps"] for r in moves] != list(range(start["row"]+1, end["row"]+1))
            or any(not r["checks"] or r["checks"][-1][0] != r["env"]["physics_step"] for r in moves)
            or any(s["side"] != side for s in samples)):
        raise ValueError("physics samples do not cover the native skill rows")
    frames = [json.loads(path.read_text()) for path in folder.glob("frame-*.json")]
    for s in (start, end):
        matches = [f for f in frames if (f["env"]["steps"], f["env"]["physics_step"]) == (s["row"], s["step"])]
        if len(matches) != 1 or matches[0]["measured"] != s["arms"] or matches[0]["objects_xyz_wxyz"] != s["objects"]:
            raise ValueError("physics evidence disagrees with independent boundary")
        if set(s["objects"]) != set(OBJECTS[matches[0]["case"]]):
            raise ValueError("missing task object")
    other = "right" if side == "left" else "left"
    reference = start["arms"][other]
    objects = {k: [0., 0.] for k in start["objects"]}
    peaks = dict.fromkeys(LIMITS, 0.)
    base_reported, base_loaded, _ = contact_sets(start["contacts"])
    reported, loaded, violations = set(), set(), {}
    for s in samples:
        if s["objects"].keys() != objects.keys():
            raise ValueError("task object identity changed")
        for name, pose in s["objects"].items():
            d, angle = pose_drift(start["objects"][name], pose)
            objects[name] = [max(objects[name][0], d), max(objects[name][1], angle)]
            peaks["object_m"] = max(peaks["object_m"], d)
            peaks["object_deg"] = max(peaks["object_deg"], angle)
        arm = s["arms"][other]
        dist, angle = pose_drift(reference["end_pose"], arm["end_pose"])
        q = np.asarray(arm["joints_pos"], dtype=float)
        if q.shape != (6,) or not np.isfinite(q).all() or not 0 <= arm["gripper"] <= 1:
            raise ValueError("invalid passive-arm measurement")
        peaks["passive_joint_rad"] = max(peaks["passive_joint_rad"], float(np.max(abs(q-reference["joints_pos"]))))
        peaks["passive_tcp_m"] = max(peaks["passive_tcp_m"], dist)
        peaks["passive_tcp_deg"] = max(peaks["passive_tcp_deg"], angle)
        peaks["passive_gripper"] = max(peaks["passive_gripper"], abs(arm["gripper"] - reference["gripper"]))
        seen, force, blocking = contact_sets(s["contacts"])
        reported.update(seen)
        loaded.update(force)
        new_moving = {pair for pair in force - base_loaded if any(v.split("/")[0] in (*SIDES, "aux") for v in pair)}
        for pair in sorted(blocking | new_moving):
            violations.setdefault(pair, s["step"])
    return dict(passed=not violations and all(peaks[k] <= v for k, v in LIMITS.items()), physics_steps=len(samples)-1,
                start_step=start["step"], end_step=end["step"], peaks=peaks, limits=LIMITS,
                object_peaks_m_deg=objects, baseline_reported=list(map(list, sorted(base_reported))),
                baseline_loaded=list(map(list, sorted(base_loaded))), reported_pairs=list(map(list, sorted(reported))),
                loaded_pairs=list(map(list, sorted(loaded))),
                violations=[dict(pair=list(pair), first_step=step) for pair, step in sorted(violations.items())])

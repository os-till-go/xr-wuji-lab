import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from experiments.grasp_recovery import contact_audit as ca


def pair(a, b, impulse=.1, separation=-.0001):
    return dict(pair=sorted([a, b]), points=1, impulse_ns=impulse, min_separation_m=separation)


class ContactAudit(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        arm = dict(joints_pos=[0.] * 6, gripper=1., end_pose=[0., 0., .5, 0., 0., 0., 1.])
        self.template = dict(side="left", objects={k: [0., 0., 1., 1., 0., 0., 0.] for k in ca.OBJECTS["B01"]},
                             arms={"left": arm, "right": arm},
                             contacts=[pair("base/frame#1", "table"), pair("left/finger1#2", "left/finger2#3")])
        self.samples = []
        for step, row in ((100, 32), (101, 33), (102, 33), (103, 34)):
            sample = json.loads(json.dumps(dict(self.template, row=row, step=step)))
            self.samples.append(sample)
        for i, s in enumerate((self.samples[0], self.samples[-1])):
            frame = dict(case="B01", measured=s["arms"], objects_xyz_wxyz=s["objects"],
                         env=dict(steps=s["row"], physics_step=s["step"]))
            (self.folder / f"frame-{i}.json").write_text(json.dumps(frame))
        moves = [dict(env=dict(steps=33, physics_step=102), checks=[[101, False], [102, False]]),
                 dict(env=dict(steps=34, physics_step=103), checks=[[103, False]])]
        self.write("skill.jsonl", moves)

    def write(self, name, rows):
        (self.folder / name).write_text("".join(json.dumps(r) + "\n" for r in rows))

    def audit(self):
        self.write("skill-physics.jsonl", self.samples)
        return ca.audit(self.folder)

    def test_existing_internal_preload_base_and_unloaded_proximity_are_visible(self):
        self.samples[1]["contacts"].append(pair("left/link3#5", "object/block3", 0., .002))
        result = self.audit()
        self.assertTrue(result["passed"])
        self.assertEqual(result["physics_steps"], 3)
        self.assertIn(["base/frame#1", "table"], result["baseline_loaded"])
        self.assertIn(["left/link3#5", "object/block3"], result["reported_pairs"])
        self.assertNotIn(["left/link3#5", "object/block3"], result["loaded_pairs"])
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_intermediate_contacts_object_drift_and_passive_motion_are_audited(self):
        s = self.samples[2]
        for x, y in (("left/link#5", "object/block1"), ("left/link#5", "right/link#6"),
                     ("left/link#5", "left/link#4"), ("left/link#5", "table")):
            s["contacts"].append(pair(x, y, 0., -.001))
        s["objects"]["block2"][0] += .003
        s["arms"]["right"]["joints_pos"][3] = .03
        s["arms"]["right"]["gripper"] = .88
        result = self.audit()
        self.assertFalse(result["passed"])
        self.assertEqual([r["first_step"] for r in result["violations"]], [102] * 4)
        self.assertEqual(result["peaks"]["object_m"], .003)
        self.assertEqual(result["peaks"]["passive_joint_rad"], .03)
        self.assertAlmostEqual(result["peaks"]["passive_gripper"], .12)

    def test_missing_step_and_swapped_terminal_state_are_rejected(self):
        deleted = self.samples.pop(1)
        with self.assertRaisesRegex(ValueError, "cover the native"):
            self.audit()
        self.samples.insert(1, deleted)
        self.samples[-1]["objects"]["block1"][1] = 1.
        with self.assertRaisesRegex(ValueError, "independent boundary"):
            self.audit()

    def test_fixed_children_follow_an_actuated_link_and_static_base_is_separate(self):
        def link(i, name, parent, kind):
            return NS(entity=NS(per_scene_id=i, name=name), parent=parent, joint=NS(type=kind))
        root = link(1, "root", None, "fixed")
        left, right = [link(i, "link", root, "revolute") for i in (2, 3)]
        wrist = link(4, "bracket", left, "fixed")
        extra = link(5, "other", root, "prismatic")
        art = NS(get_links=lambda: [root, left, right, wrist, extra])
        robot = NS(left_entity=art, right_entity=art, left_arm_joints=[NS(child_link=left)],
                   right_arm_joints=[NS(child_link=right)], left_gripper=[], right_gripper=[])
        groups = {i: name.split("/")[0] for i, name in ca.robot_links(robot).items()}
        self.assertEqual(groups, {1: "base", 2: "left", 3: "right", 4: "left", 5: "aux"})

    def test_recorder_samples_initial_and_each_real_step_and_restores_after_interrupt(self):
        class Scene:
            calls = 0

            def step(self):
                self.calls += 1

            def get_contacts(self):
                return []

        scene = Scene()
        env = NS(scene=scene, robot=NS(), table=NS(per_scene_id=11), take_action_cnt=32)
        for i, name in enumerate(ca.OBJECTS["B01"]):
            setattr(env, name, NS(actor=NS(per_scene_id=i), get_pose=lambda: NS(p=[0, 0, 1], q=[1, 0, 0, 0])))
        worker = NS(task="blocks_ranking_rgb", env=env, steps=100, state=lambda s: {"arm": self.template["arms"][s]})
        with patch.object(ca, "robot_links", return_value={}), self.assertRaises(InterruptedError):
            with ca.record(worker, self.folder):
                env.take_action_cnt = 33
                env.scene.step()
                env.scene.step()
                raise InterruptedError()
        self.assertIs(env.scene, scene)
        self.assertEqual(scene.calls, 2)
        logged = list(map(json.loads, (self.folder / "skill-physics.jsonl").read_text().splitlines()))
        self.assertEqual([(r["step"], r["row"]) for r in logged], [(100, 32), (101, 33), (102, 33)])


if __name__ == "__main__":
    unittest.main()

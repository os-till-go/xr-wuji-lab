"""CPU tests for the paired simulation replay, including the native dispatch loop."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import cases
from experiments.phase2 import paired_replay as pair
from experiments.phase2 import pi05_policy as policy
from experiments.phase2 import robotwin_probe as probe


class Worker:
    def __init__(self, spec, stop=None):
        self.spec = spec
        self.args = {"embodiment": ["aloha-agilex"]}
        self.rows = self.steps = 0
        self.position = 0.
        self.closed = False
        self.stop = stop
        self.env = SimpleNamespace(scene=SimpleNamespace(step=lambda: None), check_success=lambda: False,
                                   take_action=self.take_action, set_instruction=lambda text: None)
        for name in probe.OBJECTS[spec["case"]]:
            setattr(self.env, name, SimpleNamespace(get_pose=lambda: SimpleNamespace(p=[0., 0., 0.],
                                                                                   q=[1., 0., 0., 0.])))

    def close(self):
        self.closed = True

    def env_state(self):
        return dict(self.spec, steps=self.rows, physics_step=self.steps, success=False, done=False)

    def state(self, side):
        return {"arm": dict(joints_pos=[0.] * 6, gripper=0.5, end_pose=[self.position] + [0.] * 6)}

    def observation(self):
        raw = dict(left_arm=[0.] * 6, right_arm=[0.] * 6, left_gripper=0., right_gripper=0., vector=[0.] * 14)
        rgb = {name: {"rgb": np.zeros((240, 320, 3), np.uint8)} for name in probe.CAMERAS}
        return dict(joint_action=raw, observation=rgb)

    def take_action(self, action, action_type):
        self.rows += 1
        self.position = float(action[0])
        self.env.scene.step()
        self.env.check_success()
        if self.stop and self.rows == 4:
            self.stop.touch()


class Pairs(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.compare = self.root / "compare"
        self.source.mkdir()
        self.compare.mkdir()
        self.workers = []
        self.prepare("B01")

    def prepare(self, case):
        self.spec = cases.select(case)
        worker = Worker(self.spec)
        reset = probe.capture(worker, self.spec, self.source, 0)
        self.ref = dict(self.spec, arms=reset["measured"], reset_camera_rgb_sha256=reset["rgb"])
        a, b = policy.SUBGOALS[case]
        with (self.source / "actions.jsonl").open("x") as journal:
            for i, prompts in enumerate(((a,), (b, a, b))):
                for j, prompt in enumerate(prompts):
                    values = np.full((32, 14), 0.25 if prompt == b else 0.5, np.float32)
                    reply = dict(frame=f"frame-{i}.npz", actions=values.tolist(), prompt=prompt, seed=42 + i,
                                 token_sha256=prompt, action_sha256=probe.digest(values),
                                 device="cpu", images={"cam": str(i)})
                    probe.write_json(self.compare / f"prediction-{i}-{j}.json", reply)
                    if j == 0:
                        probe.write_json(self.source / f"reply-{i}.json", reply)
                        probe.execute_chunk(worker, values, 32, lambda: False, journal)
                        probe.capture(worker, self.spec, self.source, i + 1)
        probe.write_json(self.source / "terminal.json", dict(state=worker.env_state(), policy_exited=True))

    def inputs(self):
        return pair.load_pair(self.ref, self.source, self.compare)

    def play(self, stop=False):
        def create():
            worker = Worker(self.spec, self.root / "STOP" if stop else None)
            self.workers.append(worker)
            return worker
        return pair.replay_pair(self.ref, *self.inputs(), self.root, create)

    def test_switch_and_hold(self):
        data = self.play()
        self.assertEqual([w.rows for w in self.workers], [64, 64])
        self.assertTrue(all(w.closed for w in self.workers))
        self.assertEqual(data["switch_minus_hold"]["block1"]["left_mm"], -250.)
        self.assertTrue(data["diagnostic_only"])
        self.assertEqual(data["prompts"]["hold"], [policy.SUBGOALS["B01"][0]] * 2)

    def test_cans_and_preflight_without_simulator(self):
        self.source = self.root / "cans"
        self.compare = self.root / "cans-compare"
        self.source.mkdir()
        self.compare.mkdir()
        self.prepare("C01")
        ref = self.root / "reference.json"
        probe.write_json(ref, self.ref)
        with patch("sys.argv", ["pair", "--reference", str(ref), "--probe", str(self.source),
                                "--comparison", str(self.compare)]), patch("builtins.print"):
            pair.main()
        self.assertIn("object2", self.play()["hold"])

    def test_prevent_mismatched_predictions(self):
        path = self.compare / "prediction-1-1.json"
        original = pair.read(path)
        for change in [dict(seed=42), dict(frame="frame-0.npz"), dict(device="cuda:0"),
                       dict(images={"cam": "0"}), dict(action_sha256="bad"),
                       dict(token_sha256=policy.SUBGOALS["B01"][1])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                path.write_text(json.dumps(dict(original, **change)))
                self.inputs()

    def test_stop_closes_worker_and_skips_second_branch(self):
        with self.assertRaises(InterruptedError):
            self.play(stop=True)
        self.assertEqual([w.rows for w in self.workers], [4])
        self.assertTrue(self.workers[0].closed)

    def test_incomplete_dispatch(self):
        path = self.source / "actions.jsonl"
        path.write_text("\n".join(path.read_text().splitlines()[:-1]))
        with self.assertRaisesRegex(ValueError, "dispatch mismatch"):
            self.inputs()

    def test_fail_before_second_block_on_fork_drift(self):
        path = self.source / "frame-1.json"
        changed = pair.read(path)
        changed["objects_xyz_wxyz"]["block2"][0] = 0.01
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "objects_xyz_wxyz"):
            self.play()
        self.assertEqual([w.rows for w in self.workers], [32])
        self.assertTrue(self.workers[0].closed)

    def test_no_hold_on_switch_drift(self):
        path = self.source / "frame-2.json"
        changed = pair.read(path)
        changed["rgb"]["head"] = "different"
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "rgb"):
            self.play()
        self.assertEqual([w.rows for w in self.workers], [64])

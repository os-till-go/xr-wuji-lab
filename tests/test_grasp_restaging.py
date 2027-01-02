"""Regression tests for motion ownership and return to the original policy."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

import cases
from experiments.grasp_recovery import restaging as skill
from experiments.phase2 import pi05_policy, robotwin_probe as probe
from test_paired_replay import Worker


class ArmWorker(Worker):
    def __init__(self, spec):
        super().__init__(spec)
        self.env.last_plan = {"ok": [True, True]}
        self.native = np.zeros(14)
        self.native[[6, 13]] = 1

    def env_state(self):
        return dict(super().env_state(), episode_id="0")

    def state(self, side):
        offset = 0 if side == "left" else 7
        q = self.native[offset:offset + 6]
        return {"arm": dict(joints_pos=q.tolist(), gripper=float(self.native[offset + 6]),
                            end_pose=[q[0] / 2, 0., 0.8, 0., 0., 0., 1.])}

    def observation(self):
        obs = super().observation()
        v = self.native.tolist()
        obs["joint_action"] = dict(left_arm=v[:6], left_gripper=v[6], right_arm=v[7:13],
                                   right_gripper=v[13], vector=v)
        return obs

    def take_action(self, action, action_type):
        self.native = np.array(action)
        super().take_action(action, action_type)


class Restaging(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.spec = cases.select("B01")
        self.prompt = self.spec["instruction"]
        self.worker = ArmWorker(self.spec)
        self.ex = skill.Executor(self.worker, self.folder, self.prompt, lambda: False)
        self.log = io.StringIO()
        self.start = self.frame(0)

    def frame(self, index):
        return probe.capture(self.worker, self.spec, self.folder, index)

    def reply(self, index, seed):
        a = np.tile(self.worker.native, (32, 1))
        a[:, 0], a[:, 6] = 0.1, 0.02
        path = self.folder / f"frame-{index}.npz"
        identity = pi05_policy.observation_id(path, pi05_policy.observation(path, self.prompt))
        return dict(frame=path.name, input_id=identity, actions=a.tolist(), action_sha256=probe.digest(a),
                    seed=seed, images={"high": "abc"}, prompt=self.prompt)

    def close_and_restage(self):
        first = self.reply(0, 42)
        self.ex.policy(self.start, first["frame"], first, 32, self.log)
        fork = self.frame(1)
        receipt = self.ex.restage(fork, side="left", staging=self.start, target="blue", journal=self.log)
        return first, fork, receipt

    def test_receipt_new_frame_and_one_token(self):
        old_reply, fork, receipt = self.close_and_restage()
        self.assertEqual((receipt["start_row"], receipt["end_row"], receipt["rows"]), (32, 44, 12))
        post = self.frame(2)
        with self.assertRaisesRegex(ValueError, "not visible"):
            self.ex.handback(post, target_visible=False)
        with self.assertRaisesRegex(ValueError, "does not own"):
            self.ex.policy(post, "frame-2.npz", self.reply(2, 43), 32, self.log)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.ex.handback(fork, target_visible=True)
        self.assertEqual(self.ex.handback(post, target_visible=True)["opening"], 1.)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.ex.policy(post, "frame-2.npz", old_reply, 32, self.log)
        with self.assertRaisesRegex(ValueError, "wrong instruction"):
            self.ex.policy(post, "frame-2.npz", dict(self.reply(2, 43), prompt="Open it"), 32, self.log)
        self.assertEqual(self.worker.rows, 44)
        self.ex.policy(post, "frame-2.npz", self.reply(2, 43), 32, self.log)
        with self.assertRaisesRegex(ValueError, "unused intervention"):
            self.ex.restage(self.frame(3), side="left", staging=self.start, target="blue", journal=self.log)
        events = [json.loads(line)["event"] for line in self.ex.events.read_text().splitlines()]
        self.assertEqual(events, ["acquired", "intent", "receipt", "intent", "receipt", "visibility_unknown",
                                  "handback", "intent", "receipt"])
        actions = [json.loads(line)["action"] for line in self.log.getvalue().splitlines()]
        self.assertEqual(len(actions), 76)
        self.assertTrue(all(a[7:] == fork["native"][7:] for a in actions[32:44]))

    def test_exclusive_even_after_unknown_receipt(self):
        with self.assertRaisesRegex(ValueError, "already owned"):
            skill.Executor(self.worker, self.folder, self.prompt, lambda: False)
        with patch.object(probe, "execute_chunk", side_effect=RuntimeError("no response")):
            with self.assertRaisesRegex(RuntimeError, "no response"):
                self.ex.policy(self.start, "frame-0.npz", self.reply(0, 42), 32, self.log)
        self.assertEqual(self.ex.state, "unknown_receipt")
        with self.assertRaisesRegex(ValueError, "does not own"):
            self.ex.policy(self.start, "frame-0.npz", self.reply(0, 42), 32, self.log)

    def test_reject_anchor_substitution_and_invalid_grip(self):
        self.ex.policy(self.start, "frame-0.npz", self.reply(0, 42), 32, self.log)
        fork = self.frame(1)
        wrong = dict(self.start, timestamp_ns=self.start["timestamp_ns"] - 1)
        with self.assertRaisesRegex(ValueError, "unknown or stale"):
            self.ex.restage(fork, side="left", staging=wrong, target="blue", journal=self.log)
        with self.assertRaisesRegex(ValueError, "outside"):
            skill.skill_actions(self.start, "left", self.start)
        with self.assertRaisesRegex(ValueError, "outside"):
            bad = dict(self.start, native=[0.] * 14)
            skill.skill_actions(fork, "left", bad)
        self.assertEqual(self.worker.rows, 32)

    def test_partial_policy_discards_tail_and_checks_episode_binding(self):
        reply = self.reply(0, 42)
        with self.assertRaisesRegex(ValueError, "different observation"):
            self.ex.policy(self.start, "frame-0.npz", dict(reply, input_id="other-episode"), 32, self.log)
        self.ex.policy(self.start, "frame-0.npz", reply, 6, self.log)
        self.ex.restage(self.frame(1), side="left", staging=self.start, target="blue", journal=self.log)
        post = self.frame(2)
        self.ex.handback(post, target_visible=True)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.ex.policy(post, "frame-2.npz", reply, 26, self.log)
        self.assertEqual(self.worker.rows, 18)

    def test_timeout_at_ownership_changes(self):
        self.ex.policy(self.start, "frame-0.npz", self.reply(0, 42), 32, self.log)
        frame = self.frame(1)
        with patch.object(skill.time, "time_ns", return_value=frame["timestamp_ns"] + 5_000_000_001):
            with self.assertRaisesRegex(ValueError, "stale camera"):
                self.ex.restage(frame, side="left", staging=self.start, target="blue", journal=self.log)
        self.assertEqual(self.worker.rows, 32)

    def test_partial_dispatch_and_stop(self):
        def stopped():
            return self.worker.rows >= 4
        self.ex.stopped = stopped
        with self.assertRaisesRegex(InterruptedError, "incomplete"):
            self.ex.policy(self.start, "frame-0.npz", self.reply(0, 42), 32, self.log)
        self.assertEqual(self.worker.rows, 4)
        self.assertEqual(self.ex.state, "unknown_receipt")


if __name__ == "__main__":
    unittest.main()

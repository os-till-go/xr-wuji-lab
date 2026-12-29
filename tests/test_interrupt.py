"""Offline counterexamples for the in-flight Stop diagnostic."""
import unittest

from verify_interrupt import check_boundary


class Interrupt(unittest.TestCase):
    def setUp(self):
        events = ["dispatch", "judgment", "reply", "dispatch", "progress", "interrupted", "locked"]
        self.rows = [dict(event=e, mono_ns=i * 10, action="one" if i < 3 else "two")
                     for i, e in enumerate(events)]
        for i, step in [(1, 347), (4, 400), (5, 447)]:
            self.rows[i]["step"] = step
        self.rows[0]["request_id"] = "a"
        self.rows[1]["completion"] = "target_reached"
        self.rows[2]["rejected"] = False
        self.rows[3]["request_id"] = "b"
        self.states = [dict(physics_step=447, steps=2, episode_id="0") for _ in range(2)]
        self.stop = dict(cause="rap_stop", mono_ns=49)

    def check(self):
        return check_boundary(self.rows, self.stop, "one", "two", self.states)

    def test_stopped(self):
        self.assertEqual(self.check()["post_stop_steps"], [447, 447])

    def test_late_dispatch(self):
        self.rows.append(dict(event="dispatch", action="three", mono_ns=65))
        with self.assertRaises(ValueError):
            self.check()

    def test_late_progress(self):
        self.rows.insert(5, dict(event="progress", action="two", mono_ns=49, step=448))
        with self.assertRaises(ValueError):
            self.check()

    def test_moving_after_stop(self):
        self.states[1]["physics_step"] += 1
        with self.assertRaises(ValueError):
            self.check()

    def test_stop_after_interruption(self):
        self.stop["mono_ns"] = 51
        with self.assertRaises(ValueError):
            self.check()

    def test_wrong_action(self):
        self.rows[5]["action"] = "one"
        with self.assertRaises(ValueError):
            self.check()

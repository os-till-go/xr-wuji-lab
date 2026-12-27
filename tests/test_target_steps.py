import unittest

from audit_target_steps import summarize


class TargetStepsTest(unittest.TestCase):
    def test_repeated_boundaries_and_trailing_attempt(self):
        left = [{"instance_id": "left"}]
        right = [{"instance_id": "right"}]
        targets = [(0, left), (0, right), (0, left + right), (5, right)]
        result = summarize(targets, [{"physics_step": 5, "success": False}], 5)
        self.assertEqual(result["zero_delta"], {"left": 1, "right": 2})
        self.assertEqual(result["longest_zero_streak"], 2)

    def test_partial_tail_is_not_a_closed_interval(self):
        with self.assertRaisesRegex(ValueError, "boundaries"):
            summarize([(0, []), (5, [])], [{"physics_step": 5}], 7)

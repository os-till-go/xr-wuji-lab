import contextlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from experiments.grasp_recovery import pilot, score
from experiments.phase2 import pi05_policy, robotwin_probe as probe
from test_grasp_restaging import ArmWorker


class FiniteWorker(ArmWorker):
    def env_state(self):
        e = super().env_state()
        return dict(e, done=e["steps"] >= 64)


@contextlib.contextmanager
def fake_model(*args):
    def predict(request):
        values = np.zeros((32, 14))
        values[:, 6] = 0.06
        values[:, 13] = 1.
        path = Path(request["frame"])
        input_id = pi05_policy.observation_id(path, pi05_policy.observation(path, request["prompt"]))
        return dict(request, frame=path.name, actions=values.tolist(), input_id=input_id,
                    action_sha256=probe.digest(values), images={"high": "test"}, token_sha256="test")
    yield predict


class Pilot(unittest.TestCase):
    def test_both_arms_and_prefix_audit(self):
        from experiments.grasp_recovery.monitor import Monitor
        spec = dict(pilot.roster()["S1"])
        with TemporaryDirectory() as temp, patch.object(pilot, "model_pipe", fake_model), \
                patch.dict(os.environ, OPENPI_PYTHON="test"):
            for arm in "AB":
                folder = Path(temp) / "S1" / arm
                folder.mkdir(parents=True)
                worker = FiniteWorker(dict(spec, case="B01"))
                cost = dict(pair="S1", arm=arm, policy_requests=0, manual_resets=0,
                            start_ns=0, end_ns=10**9)
                def observe(_, **kwargs):
                    eligible = kwargs["row"] == 32
                    return dict(state="persistent" if eligible else "normal", eligible=eligible,
                                anchor_row=0 if eligible else None, side="left", target="blue")
                with patch.object(Monitor, "observe", observe), patch.object(Monitor, "visible", return_value=True):
                    cost["status"] = pilot.episode(worker, spec, arm, folder, Path(temp), cost)
                probe.write_json(folder / "outcome.json", dict(cost, state=worker.env_state()))
            report = score.cohort(Path(temp))
            self.assertEqual(report["valid_pairs"], 1)
            self.assertEqual(report["pairs"]["S1"]["prefix"], dict(status="matched", row=32))
            self.assertEqual(report["pairs"]["S1"]["B"]["intervention"], 32)
            self.assertEqual(report["net_rescues"], 0)
            self.assertEqual(report["costs"]["A"]["successes"], 0)
            self.assertEqual(report["costs"]["B"]["total_s"], 1)

    def test_failed_and_unclosed_attempts_keep_costs_even_without_complete_json(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            a = root / "S1/A"
            b = root / "S1/B"
            a.mkdir(parents=True)
            b.mkdir()
            outcome = dict(pair="S1", arm="A", status="unknown_receipt", policy_requests=1,
                           manual_resets=0, start_ns=0, end_ns=2*10**9)
            probe.write_json(a / "outcome.json", outcome)
            for name in ("actions.jsonl", "monitor.jsonl", "executor.jsonl"):
                (a / name).write_text('{"partial":')
            probe.write_json(b / "attempt.json", dict(start_ns=b.stat().st_mtime_ns))
            report = score.cohort(root, clips=True)
            self.assertEqual(report["costs"]["A"]["total_s"], 2)
            self.assertEqual(report["costs"]["B"]["attempts"], 1)
            self.assertEqual(report["costs"]["B"]["unclosed"], 1)
            self.assertEqual(report["net_rescues"], None)

    def test_supplement_asymmetry_is_a_preintervention_difference(self):
        env = dict(task="test", seed=0, steps=0, physics_step=0, done=False, success=False)
        frame = dict(case="test", native=[], rgb={}, objects_xyz_wxyz={}, measured={}, env=env)
        info = dict(success=False, intervention=None, intake_frame=frame, supplement_records=[], policy_inputs=[])
        a = (info, {0: (0, frame)}, [], [])
        b = (dict(info, supplement_records=[dict(row=0, rgb={})]), a[1], [], [])
        self.assertEqual(score.common_prefix(a,b), ("supplementary_observation", 0))


if __name__ == "__main__":
    unittest.main()

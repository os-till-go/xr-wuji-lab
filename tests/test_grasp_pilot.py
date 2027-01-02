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


if __name__ == "__main__":
    unittest.main()

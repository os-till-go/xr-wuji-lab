"""Offline checks of the fixed checkpoint and budget, without creating a simulator."""
from pathlib import Path
import os
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from experiments.grasp_recovery import fault_run, fault_score, faults, pilot, score
from experiments.grasp_recovery.monitor import Monitor
from experiments.phase2 import robotwin_probe as probe
from test_grasp_pilot import fake_model
from test_grasp_restaging import ArmWorker


class FaultCheckpointTest(unittest.TestCase):
    def test_all_four_original_budgets_survive_initialization(self):
        for index, remaining in [(26, 771), (27, 779), (42, 764), (166, 624)]:
            task, seed, prefix = faults.CASES[index]
            state = dict(steps=prefix, task=task, seed=seed, step_limit=faults.LIMITS[task],
                         done=False, success=False)
            arrays = {k: np.array([1., 2.]) for k in (*faults.STATE_KEYS, "drives", "grip")}
            archive = dict(arrays, steps=np.asarray(prefix))
            self.assertEqual(faults.check_checkpoint(state, arrays, archive, index=index), remaining)
            for wrong in (dict(steps=0), dict(step_limit=prefix+remaining+1), dict(seed=seed+1),
                          dict(done=True), dict(success=True)):
                with self.assertRaises(ValueError):
                    faults.check_checkpoint(dict(state, **wrong), arrays, archive, index=index)

    def test_state_shape_drift_and_nonfinite_values_fail(self):
        original = {k: np.arange(3.) for k in (*faults.STATE_KEYS, "drives", "grip")}
        for wrong in ([0., 1., 2.001], [[0., 1., 2.]], [0., 1., float("nan")]):
            with self.assertRaises(ValueError):
                faults.compare_state(dict(original, qpos=wrong), original)

    def test_mutated_release_rejected_before_reading_archives(self):
        with TemporaryDirectory() as folder:
            (Path(folder) / "index.csv").write_text("platform,index\n")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                faults.inspect_release(Path(folder))


class FakePrefix(fault_run.FaultPrefix):
    """A fabricated 36-row input. All real evaluation seeds remain untouched."""
    def __init__(self):
        self.record = dict(index=-1, sample_id="synthetic", seed=0, remaining=1164)
        self.actions = np.zeros((36, 14))
        self.actions[:, 0], self.actions[:, 6], self.actions[:, 13] = 0.1, 0.02, 1.0
        self.scenario = dict(episode_idx=0)
        self.spec = dict(pair="fake", case="fake", task="blocks_ranking_rgb", instruction="synthetic",
                         seed=0, config="demo_clean", step_limit=1200)
        self.cursor = 0
        self.checked = False
        self.snapshot = dict(steps=36)
        for name in faults.STATE_KEYS:
            self.snapshot["start_" + name] = np.array([0.])
        for name in (*faults.STATE_KEYS, "drives", "grip"):
            self.snapshot[name] = np.array([36.])

    def live_state(self, worker, *, initial):
        names = faults.STATE_KEYS if initial else (*faults.STATE_KEYS, "drives", "grip")
        return {k: np.array([float(worker.rows)]) for k in names}


class EndWorker(ArmWorker):
    def __init__(self, spec):
        super().__init__(dict(spec, case="B01"))
        self.env.check_success = lambda: self.rows >= 68

    def env_state(self):
        return dict(super().env_state(), done=self.rows >= 68, success=self.rows >= 68)


class FaultRunnerTest(unittest.TestCase):
    def test_condition_requires_four_valid_closed_pairs_and_no_rescue_or_harm(self):
        base = dict(open_attempts=[], valid_pairs=4, harms=0, rescues=0,
                    costs={side: {"attempts": 4} for side in "AB"})
        self.assertTrue(fault_run.eligible(base))
        for change in (dict(open_attempts=["A"]), dict(valid_pairs=3), dict(harms=1), dict(rescues=1)):
            self.assertFalse(fault_run.eligible(dict(base, **change)))

    def test_fork_failure_never_dispatches_policy(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, OPENPI_PYTHON="test"), \
                patch.object(pilot, "model_pipe", fake_model), \
                patch.dict(faults.CASES, {-1: ("blocks_ranking_rgb", 0, 36)}):
            fault = FakePrefix()
            fault.snapshot["qvel"] = np.array([36.1])
            worker = EndWorker(fault.spec)
            cost = dict(policy_requests=0)
            with self.assertRaisesRegex(ValueError, "checkpoint differs"):
                pilot.episode(worker, fault.spec, "B", Path(tmp), Path(tmp), cost, fault=fault)
            self.assertEqual(worker.rows, 36)
            self.assertEqual(cost["policy_requests"], 0)
            self.assertFalse(fault.checked)

    def test_paired_partial_prefix_handoff_original_prompt_seed_and_audit(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, OPENPI_PYTHON="test"), \
                patch.object(pilot, "model_pipe", fake_model), \
                patch.dict(faults.CASES, {-1: ("blocks_ranking_rgb", 0, 36)}):
            records = {}
            for arm in "AB":
                folder = Path(tmp) / "fake" / arm
                folder.mkdir(parents=True)
                fault = FakePrefix()
                worker = EndWorker(fault.spec)
                cost = dict(start_ns=time.time_ns(), policy_requests=0, manual_resets=0)

                def observe(_, **kwargs):
                    active = kwargs["row"] in (32, 36)
                    return dict(state="persistent" if active else "normal", eligible=active, side="left",
                                anchor_row=0, target="blue", target_visible=True)
                with patch.object(Monitor, "observe", observe), patch.object(Monitor, "visible", return_value=True):
                    status = pilot.episode(worker, fault.spec, arm, folder, Path(tmp), cost, fault=fault)
                self.assertEqual(status, "native_terminal")
                self.assertTrue(fault.checked)
                self.assertEqual(set(worker._grasp_writer.trail) & set(range(37)), set(range(37)))
                self.assertEqual(score.read(folder / "request-2.json")["seed"] if arm == "A" else
                                 score.read(folder / "request-3.json")["seed"], 42)
                probe.write_json(folder / "runtime.json", dict(release=faults.RELEASE,
                                 versions={"sapien": "3.0.0b1", "mplib": "0.2.1"}))
                probe.write_json(folder / "outcome.json",
                                 dict(cost, pair="fake", arm=arm, seed=0, fault_index=-1, state=worker.env_state(),
                                      status=status, prefix_verified=True, end_ns=time.time_ns()))
                records[arm] = fault_score.audit(folder, fault)
                self.assertEqual(records[arm][0]["rows_after_fault"], 32)
            self.assertEqual(records["B"][0]["intervention"], 36)
            self.assertEqual(score.common_prefix(records["A"], records["B"]), ("matched", 36))


if __name__ == "__main__":
    unittest.main()

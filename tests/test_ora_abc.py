"""Local fixtures for the official one-trial ABC result format."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments.phase2 import ora_abc as abc


class NativeOra(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.task = abc.TASKS[0]
        self.out = self.root / "existing"
        self.base = self.out / self.task / "seed-000"
        self.base.parent.mkdir(parents=True)
        self.result = dict(task=self.task, seed=0, status="complete", success=True, chunks=4,
                           termination_reason="task_done", prompt="Grab it", prompt_updates=[],
                           elapsed_seconds=1.2, reasoning_turns=1,
                           revisions=dict(ora=abc.ORA, abc_rigor=abc.RIGOR, abc_rigor_pinned=abc.RIGOR))

    def summary(self, **changes):
        data = dict(self.result, **changes)
        report = dict(trials=1, success=int(data["success"]), per_task={self.task: {}}, **{data["status"]: 1})
        (self.out / "report.json").write_text(json.dumps(report))
        self.base.with_suffix(".json").write_text(json.dumps(data))
        return abc.summarize(self.out, self.task, 0)

    def test_cumulative_tokens_not_double_counted(self):
        rows = [dict(output_text_tokens=5, output_action_tokens=n) for n in (8, 16)]
        self.base.with_suffix(".steps.jsonl").write_text("\n".join(map(json.dumps, rows)))
        result = self.summary()
        self.assertEqual(result["last_reported_totals"]["output_action_tokens"], 16)
        self.assertTrue(result["diagnostic_only"])

    def test_server_and_context_exhaustion_are_distinct(self):
        self.assertIsNone(self.summary(status="error", success=False, termination_reason=None)["success"])
        self.assertFalse(self.summary(status="error", success=False, termination_reason="token_limit")["success"])
        self.assertIsNone(self.summary()["last_reported_totals"])

    def test_wrong_seed_or_runtime(self):
        with self.assertRaises(ValueError):
            self.summary(seed=1)
        with self.assertRaises(ValueError):
            self.summary(revisions={"ora": "other"})

    def test_dry_run_is_one_task_and_never_dispatches(self):
        py = self.root / "envs/abc-sim/.venv/bin/python"
        py.parent.mkdir(parents=True)
        py.touch(mode=0o700)
        suite = self.root / "ora/playground/suites/abc_crank.json"
        suite.parent.mkdir(parents=True)
        suite.write_text(json.dumps(dict(abc_rigor=abc.RIGOR, seeds=[0], station="abc_crank", tasks=abc.TASKS)))
        out = self.root / "new"
        with patch("subprocess.check_output", side_effect=[abc.ORA, abc.RIGOR]), \
                patch("subprocess.run") as run, patch("builtins.print") as log, \
                patch("sys.argv", ["ora", "--root", str(self.root), "--out", str(out)]):
            abc.main()
        run.assert_not_called()
        self.assertIn("^" + self.task + "$", log.call_args.args[0])
        self.assertFalse(out.exists())
        with self.assertRaises(FileExistsError):
            abc.prepare(self.root, self.out, self.task, 0, 18371, 8800, False)

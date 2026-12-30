"""Reject replay evidence drift before a simulated branch can start."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from experiments.phase2 import reopen_probe, replay_miss
from experiments.phase2.robotwin_probe import digest, write_json


class Fork(unittest.TestCase):
    def test_reopen_measures_left_not_right_and_preserves_raw_range(self):
        values = np.zeros((32, 14))
        values[:, 13] = 3.
        values[0, 6] = -0.1
        values[1, 6] = 1.2
        values[-1, 6] = 0.3
        reply = dict(actions=values.tolist(), action_sha256=digest(values))
        self.assertEqual(reopen_probe.measure(reply), dict(min_raw=-0.1, max_raw=1.2,
                                                         max_open=1., final_open=0.3))
        with self.assertRaises(ValueError):
            reopen_probe.measure(dict(reply, action_sha256="wrong"))

    def test_miss_is_tied_to_source_and_repeat(self):
        with TemporaryDirectory() as tmp, patch.object(replay_miss.audit_loop, "audit",
                return_value=dict(case="B01", rows=480)), patch.object(replay_miss.audit_probes, "compare",
                return_value=dict(preset="lab-decision", gpt=dict(op="execute"), rua=dict(op="execute"))):
            root = Path(tmp)
            args = [root / k for k in ("source", "objects", "predictions", "gpt", "rua", "g", "r", "provider")]
            for folder in args:
                folder.mkdir()
            for name in ("source", "gpt", "rua"):
                folder = root / name
                write_json(folder / "input-14.json", dict(content=["fixture"]))
                write_json(folder / "frame-14.json", {})
                (folder / "frame-14.npz").write_bytes(b"observation")
                write_json(folder / "decision-14.json", dict(instruction=name))
            write_json(root / "gpt/probe.json", dict(case="B01", frame=14, rows=448, final=False))
            for key in ("gpt", "rua", "repeat"):
                value = float(key == "rua")
                actions = np.full((32, 14), value)
                write_json(root / "predictions" / (key + ".json"), dict(
                    frame="frame-14.npz", seed=56, prompt="rua" if value else "gpt", actions=actions.tolist(),
                    device="cpu", images={"image": "same"}, action_sha256=digest(actions), token_sha256=str(value)))
            self.assertEqual(list(replay_miss.load_pair(*args)), ["gpt", "rua"])
            for file, contents in [
                ("gpt/frame-14.npz", b"other"), ("rua/input-14.json", b'{"content":[]}'),
                ("predictions/repeat.json", json.dumps(dict(
                    replay_miss.read(root / "predictions/repeat.json"), token_sha256="different")).encode())
            ]:
                path = root / file
                original = path.read_bytes()
                path.write_bytes(contents)
                with self.assertRaises(ValueError):
                    replay_miss.load_pair(*args)
                path.write_bytes(original)

"""Reject replay evidence drift before a simulated branch can start."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from experiments.phase2 import recovery, recovery_controls, reopen_probe, replay_miss
from experiments.phase2.robotwin_probe import digest, write_json


class Fork(unittest.TestCase):
    def test_success_control_checks_task_and_original_prediction(self):
        with TemporaryDirectory() as tmp, patch.object(recovery_controls, "audit_fixed") as audit:
            source = Path(tmp)
            write_json(source / "frame-14.json", dict(env=dict(steps=448, done=False)))
            audit.return_value = dict(case="B01", mode="task", rows=457, success=True)
            recovery_controls.validate_success(source)
            audit.return_value["success"] = False
            with self.assertRaisesRegex(ValueError, "task success"):
                recovery_controls.validate_success(source)
            actions = np.zeros((32, 14))
            ref = dict(frame="frame-14.npz", device="cpu", prompt=recovery.PROMPTS["task"],
                       seed=56, images={"head": "same"}, token_sha256="original",
                       actions=actions.tolist(), action_sha256=digest(actions))
            write_json(source / "reply-14.json", ref)
            with patch.object(recovery.pi05_policy, "infer", return_value=dict(ref, token_sha256="drift")):
                with self.assertRaisesRegex(ValueError, "prediction drift"):
                    recovery_controls.compare(None, source, None, source)

    def test_require_original_miss(self):
        with TemporaryDirectory() as tmp, patch.object(recovery.audit_loop, "audit",
                return_value=dict(case="B01", rows=480)) as audit:
            source = Path(tmp)
            for steps, opening, done in [(448, 0., False), (480, 0., False), (448, 0.5, False), (448, 0., True)]:
                path = source / "frame-14.json"
                path.write_text(json.dumps(dict(env=dict(steps=steps, done=done),
                                                measured=dict(left=dict(gripper=opening)))))
                if steps == 448 and not opening and not done:
                    recovery.validate_source(source, source)
                    audit.assert_called_once_with(source, source, 38, interrupted=True)
                else:
                    with self.assertRaisesRegex(ValueError, "frozen"):
                        recovery.validate_source(source, source)

    def test_fixed_frame_controls_verify_input_and_repeat(self):
        actions = np.zeros((32, 14))
        images = {"head": "same"}

        def infer(_, frame, prompt, seed):
            return dict(frame=frame.name, device="cpu", prompt=prompt, seed=seed, images=images,
                        token_sha256=prompt, actions=actions.tolist(), action_sha256=digest(actions))

        with TemporaryDirectory() as tmp:
            source = Path(tmp)
            frame = source / "frame-14.npz"
            write_json(source / "reply-14.json", dict(images=images))
            for seed in (56, 57, 58):
                write_json(source / f"open-{seed}.json", infer(None, frame, recovery.PROMPTS["open"], seed))
            for i, change in enumerate([{}, dict(images={}), dict(token_sha256="drift"), dict(seed=57)]):
                out = source / str(i)
                out.mkdir()
                with patch.object(recovery.pi05_policy, "infer",
                                  side_effect=lambda *args: dict(infer(*args), **change)) as predict:
                    if not change:
                        result = recovery_controls.compare(None, source, source, out)
                        self.assertEqual(predict.call_count, 9)
                        self.assertEqual([r["seed"] for r in result["rows"]], [56, 57, 58])
                    else:
                        with self.assertRaises(ValueError):
                            recovery_controls.compare(None, source, source, out)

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

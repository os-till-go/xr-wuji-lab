"""CPU tests for the paired simulation replay, including the native dispatch loop."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import cases
from experiments.phase2 import compare_placement
from experiments.phase2 import compare_recovery
from experiments.phase2 import decision_probe
from experiments.phase2 import finish_recovery as finish
from experiments.phase2 import paired_replay as pair
from experiments.phase2 import pi05_policy as policy
from experiments.phase2 import placement_feedback as feedback
from experiments.phase2 import recovery
from experiments.phase2 import replay_motion
from experiments.phase2 import robotwin_probe as probe
from experiments.phase2 import review_run as review


class Worker:
    def __init__(self, spec, stop=None):
        self.spec = spec
        self.args = {"embodiment": ["aloha-agilex"]}
        self.rows = self.steps = 0
        self.position = 0.
        self.closed = False
        self.stop = stop
        self.env = SimpleNamespace(scene=SimpleNamespace(step=lambda: None, get_contacts=lambda: []),
                                   check_success=lambda: False,
                                   take_action=self.take_action, set_instruction=lambda text: None)
        for name in probe.OBJECTS[spec["case"]]:
            setattr(self.env, name, SimpleNamespace(get_pose=lambda: SimpleNamespace(p=np.zeros(3),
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
        self.env.take_action_cnt = self.rows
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


class FixedRuns(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = cases.select("B01")
        self.reference = self.root / "reset"
        self.reference.mkdir()
        probe.capture(Worker(self.spec), self.spec, self.reference, 0)

    def simulate(self, mode, chunks=2, value=0.5, succeeds=False):
        folder = self.root / mode
        folder.mkdir()
        worker = Worker(self.spec)
        if succeeds:
            worker.env.check_success = lambda: worker.steps == 34
            worker.env_state = lambda: dict(self.spec, steps=worker.rows, physics_step=worker.steps,
                                            success=worker.steps >= 34, done=worker.steps >= 34)
        reset = probe.capture(worker, self.spec, folder, 0)
        args = SimpleNamespace(fixed_prompt=mode, chunks=chunks, brain_site=None, rows=32,
                               reset=self.reference, checkpoint="unused", device="cpu")
        actions = np.full((32, 14), value, np.float32)
        stream = io.StringIO()
        for i, goal in enumerate(probe.fixed_plan(self.spec, mode, chunks)):
            reply = dict(frame=f"frame-{i}.npz", prompt=goal, seed=42 + i, images={"head": str(i)},
                         token_sha256=goal, actions=actions.tolist(), device="cpu",
                         action_sha256=probe.digest(actions))
            stream.write(json.dumps(reply) + "\n")
        stream.seek(0)
        with patch.dict(os.environ, OPENPI_PYTHON="unused"), patch("select.select", return_value=([1], [], [])), \
                patch("subprocess.Popen") as start, patch("time.sleep"):
            child = start.return_value.__enter__.return_value
            child.stdin, child.stdout, child.returncode = io.StringIO(), stream, 0
            probe.run_policy(worker, self.spec, folder, args, reset)
        return folder

    def recovery_run(self, mode):
        source = self.simulate("task", 15)
        folder = self.root / "previous" / mode
        folder.mkdir(parents=True)
        controls = folder.parent / "controls"
        controls.mkdir()
        worker = Worker(self.spec)
        fork = recovery.restore_miss(worker, source, folder, lambda: False)
        self.assertEqual(worker.rows, 448)
        args = SimpleNamespace(fixed_prompt=None, chunks=6, brain_site=None, rows=32,
                               reset=source, checkpoint="unused", device="cpu")
        prompt = recovery.PROMPTS[mode]
        replies = [dict(pair.read(source / "reply-14.json"), frame=f"frame-{i}.npz",
                        prompt=prompt, seed=42 + i) for i in range(14, 20)]
        probe.write_json(controls / f"{mode}-56.json", replies[0])
        with patch.dict(os.environ, OPENPI_PYTHON="unused"), patch("select.select", return_value=([1], [], [])), \
                patch("subprocess.Popen") as start, patch("time.sleep"):
            child = start.return_value.__enter__.return_value
            child.stdin, child.returncode = io.StringIO(), 0
            child.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in replies))
            with self.assertRaisesRegex(ValueError, "invalid recovery"):
                probe.run_policy(worker, self.spec, folder, args, fork, recovery=(13, prompt))
            start.assert_not_called()
            probe.run_policy(worker, self.spec, folder, args, fork, recovery=(14, prompt))
        return source, folder, controls, replies

    def test_reobserve_from_miss_and_reject_drift(self):
        source, folder, controls, replies = self.recovery_run("recover")

        def audit():
            return recovery.audit(folder, source, "recover", controls)

        report = audit()
        self.assertEqual([c["row"] for c in report["chunks"]], list(range(480, 641, 32)))
        self.assertEqual(report["first_half_open"], 449)
        self.assertIsNone(report["first_wide_open"])
        log = folder / "actions.jsonl"
        rows = log.read_text().splitlines()
        self.assertEqual(len(rows), 192)
        for path, bad in [
            (folder / "request-15.json", json.dumps(dict(pair.read(folder / "request-15.json"), frame="frame-14.npz"))),
            (controls / "recover-56.json", json.dumps(dict(replies[0], token_sha256="drift"))),
            (log, "\n".join(rows[:-1] + [json.dumps(dict(json.loads(rows[-1]), left_open=0.9))])),
            (log, "\n".join(rows + rows[:1])),
            (folder / "prefix.jsonl", "{}\n"),
            (folder / "STOP", '{"cause": "deadline"}'),
        ]:
            original = path.read_bytes()
            path.write_text(bad)
            with self.subTest(path=path), self.assertRaises(ValueError):
                audit()
            path.write_bytes(original)

    def finish_fixture(self, mode="task"):
        source, branch, controls, replies = self.recovery_run(mode)
        report = recovery.audit(branch, source, mode, controls)
        probe.write_json(branch / "recovery.json", report)
        with patch.object(recovery, "validate_source"):
            self.assertEqual(finish.verify_source(source, "objects", branch.parent, mode), branch)
        worker = Worker(self.spec)
        folder = self.root / "continuation" / mode
        folder.mkdir(parents=True)
        fork = finish.restore(worker, source, folder, branch, lambda: False, mode)
        self.assertEqual(worker.rows, 640)
        args = SimpleNamespace(fixed_prompt=None, chunks=finish.BUDGET, brain_site=None, rows=32,
                               reset=branch, checkpoint="unused", device="cpu")
        control = dict(replies[-1], frame="frame-20.npz", seed=62)
        return worker, folder, args, fork, control

    def test_finish_stops_on_first_success_and_audits_blue_contacts(self):
        worker, folder, args, fork, control = self.finish_fixture()
        env = worker.env
        env.check_success = judge = lambda: worker.steps == 643
        worker.env_state = lambda: dict(self.spec, steps=worker.rows, physics_step=worker.steps,
                                        success=worker.steps >= 643, done=worker.steps >= 643)
        env.block3.actor, env.table = object(), object()
        env.robot = SimpleNamespace(get_left_gripper_val=lambda: 0., get_right_gripper_val=lambda: 0.)
        env.scene.get_contacts = lambda: [SimpleNamespace(
            bodies=[SimpleNamespace(entity=env.table), SimpleNamespace(entity=env.block3.actor)],
            points=[SimpleNamespace(impulse=[0, 0, 0.001])] if worker.steps >= 642 else [])]
        with patch.dict(os.environ, OPENPI_PYTHON="unused"), patch("select.select", return_value=([1], [], [])), \
                patch("subprocess.Popen") as start, patch("time.sleep"), finish.record_placement(worker, folder):
            child = start.return_value.__enter__.return_value
            child.stdin, child.stdout, child.returncode = io.StringIO(), io.StringIO(json.dumps(control)), 0
            probe.run_policy(worker, self.spec, folder, args, fork, recovery=(20, finish.PROMPT), control=control)
        self.assertIs(env.check_success, judge)
        self.assertEqual(worker.rows, 643)
        result = finish.audit(folder, args.reset, control)
        self.assertTrue(result["success"])
        self.assertEqual(result["rows_added"], 3)
        self.assertEqual(result["placement"]["final_table_steps"], 2)
        self.assertEqual(result["placement"]["first_table_step"], 642)
        self.assertEqual(result["placement"]["final_table_only_steps"], 2)
        self.assertEqual(result["placement"]["final_table_impulse"], 0.001)
        self.assertEqual(result["placement"]["physics_steps"], 3)
        block = compare_placement.first_block(folder)
        self.assertEqual(block["row"], 643)
        self.assertTrue(block["native_success"])
        self.assertIsNone(block["first"]["released_on_table"])
        probe.write_json(folder / "finish.json", result)
        probe.write_json(folder.parent / "control-task.json", control)
        out = self.root / "comparison.csv"
        with patch.object(recovery, "validate_source"), patch.dict(recovery.PROMPTS, {"task": finish.PROMPT},
                clear=True), patch.object(policy, "infer", return_value=control) as predict:
            params = (self.root / "task", "objects", args.reset.parent, folder.parent)
            summary, = compare_recovery.compare(*params, out, model="mock")
            predict.assert_called_once_with("mock", folder / "frame-20.npz", finish.PROMPT, 62)
            self.assertEqual(summary["first_half_open"], 449)
            self.assertEqual(summary["rows_executed"], 195)
            self.assertEqual(summary["repeated_predictions"], 1)
            rows = out.read_text().splitlines()
            self.assertEqual([int(s.split(",")[1]) for s in rows[1:]], [*range(448, 641, 32), 643])
            predict.return_value = dict(control, seed=63)
            with self.assertRaisesRegex(ValueError, "prediction drift"):
                compare_recovery.compare(*params, self.root / "drift.csv", model="mock")
            self.assertFalse((self.root / "drift.csv").exists())
        for filename in ("placement.jsonl", "replayed.jsonl", "actions.jsonl"):
            path = folder / filename
            saved = path.read_bytes()
            path.write_bytes(saved + saved)
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                finish.audit(folder, args.reset, control)
            path.write_bytes(saved)

    def test_abort_before_new_actions_if_cpu_prediction_changed(self):
        worker, folder, args, fork, control = self.finish_fixture()
        with patch.dict(os.environ, OPENPI_PYTHON="unused"), patch("select.select", return_value=([1], [], [])), \
                patch("subprocess.Popen") as start:
            child = start.return_value.__enter__.return_value
            child.stdin, child.stdout, child.returncode = io.StringIO(), io.StringIO(json.dumps(control)), 0
            with self.assertRaisesRegex(ValueError, "prediction drift"):
                probe.run_policy(worker, self.spec, folder, args, fork, recovery=(20, finish.PROMPT),
                                 control=dict(control, images={"head": "other"}))
        self.assertEqual(worker.rows, 640)
        self.assertEqual((folder / "actions.jsonl").stat().st_size, 0)

    def test_midblock_observation_preserves_every_action_and_stops_immediately_on_success(self):
        worker, original, args, _, old = self.finish_fixture()
        source, branch = self.root / "task", args.reset

        def prepare(w):
            env = w.env
            for i, key in enumerate(probe.OBJECTS["B01"], 1):
                getattr(env, key).actor = SimpleNamespace(per_scene_id=i)
            env.robot = SimpleNamespace(get_left_gripper_val=lambda: 0., get_right_gripper_val=lambda: 0.)
            labels = np.zeros((240, 320, 4), np.uint32)
            labels[1:5, 1:5, 1] = 3
            camera = SimpleNamespace(get_picture=lambda channel: labels)
            env.cameras = SimpleNamespace(left_camera=camera, right_camera=camera,
                                          static_camera_list=[camera], static_camera_name=["head_camera"],
                                          get_config=lambda: {k: dict(intrinsic_cv=np.eye(3),
                                                                       extrinsic_cv=np.eye(4)) for k in probe.CAMERAS})
            def take(action, action_type):
                w.take_action(action, action_type)
                if w.rows > 640:
                    env.last_plan = dict(ok=[True, True])

            env.take_action = take

        prepare(worker)
        values = np.asarray(old["actions"], np.float32)
        values[:, 0] = np.arange(32) / 32.
        old.update(actions=values.tolist(), action_sha256=probe.digest(values))
        probe.write_json(original / "reply-20.json", old)
        with finish.record_placement(worker, original), (original / "actions.jsonl").open("x") as journal:
            probe.execute_chunk(worker, values, 32, lambda: False, journal, measure_left=True)
        probe.capture(worker, self.spec, original, 21)

        hold = self.root / "hold"
        hold.mkdir()
        baseline = Worker(self.spec)
        prepare(baseline)
        with patch.object(baseline, "observation", wraps=baseline.observation) as observe, patch("time.sleep"):
            feedback.run(baseline, source, branch, original, hold, lambda: False)
            self.assertEqual(observe.call_count, 673)
        summary = feedback.audit(hold, branch, original)
        self.assertEqual(summary["rows_executed"], [8, 24])
        self.assertEqual(summary["views"]["21"]["head"]["block3"]["pixels"], 16)
        self.assertEqual((hold / "actions.jsonl").read_bytes(), (original / "actions.jsonl").read_bytes())
        self.assertEqual((hold / "placement.jsonl").read_bytes(), (original / "placement.jsonl").read_bytes())

        fresh = self.root / "replan"
        fresh.mkdir()
        w = Worker(self.spec)
        prepare(w)
        w.env.check_success = lambda: w.steps == 651
        w.env_state = lambda: dict(self.spec, steps=w.rows, physics_step=w.steps,
                                   success=w.steps >= 651, done=w.steps >= 651)
        prediction = dict(old, frame="frame-21.npz")
        with patch("time.sleep"):
            feedback.run(w, source, branch, original, fresh, lambda: False, hold=hold, prediction=prediction)
        summary = feedback.audit(fresh, branch, original, hold=hold, prediction=prediction)
        self.assertEqual(summary["rows_executed"], [8, 3])
        self.assertEqual(w.rows, 651)
        self.assertTrue(summary["result"]["native_success"])
        self.assertEqual(summary["reason"], "done")
        self.assertEqual(w.position, values[2, 0])
        path = self.root / "series.csv"
        feedback.export_trajectories(hold, fresh, path)
        records = path.read_text().splitlines()
        self.assertEqual(len(records), 1 + 32 + 11)
        self.assertTrue(records[32].startswith("hold,672,"))
        self.assertTrue(records[-1].startswith("replan,651,"))
        self.assertTrue(records[-1].endswith(",True"))
        with self.assertRaises(FileExistsError):
            feedback.export_trajectories(hold, fresh, path)
        with self.assertRaisesRegex(ValueError, "wrong placement input"):
            feedback.audit(fresh, branch, original, hold=hold, prediction=dict(prediction, frame="offline.npz"))
        log = fresh / "placement.jsonl"
        entries = list(map(json.loads, log.read_text().splitlines()))
        entries[2]["xyz"][0] = 1.
        log.write_text("".join(json.dumps(s) + "\n" for s in entries))
        with self.assertRaisesRegex(ValueError, "shared prefix"):
            feedback.audit(fresh, branch, original, hold=hold, prediction=prediction)

    def test_action_window_cannot_overrun_or_silently_skip_a_row(self):
        w = Worker(self.spec)
        values = np.zeros((32, 14), dtype=float)
        for start, count in ((-1, 20), (8, 25), (1, 32), (8, 0), (True, 24)):
            with self.subTest(start=start, count=count), self.assertRaisesRegex(ValueError, "invalid row count"):
                probe.execute_chunk(w, values, count, lambda: False, io.StringIO(), start=start)
        self.assertEqual(w.rows, 0)

    def test_placement_contrast_requires_audited_instruction_and_stops_at_672(self):
        worker, folder, args, fork, control = self.finish_fixture()
        success = self.root / "success"
        success.mkdir()
        probe.write_json(success / "decision-14.json", dict(instruction="Place the blue block."))
        with patch.object(finish.audit_loop, "audit", return_value=dict(
                case="B01", rows=460, chunks=15, success=True, stop="done")) as check:
            alternative = finish.placement_prompt(success, self.root)
            check.return_value["success"] = False
            with self.assertRaisesRegex(ValueError, "B01 success"):
                finish.placement_prompt(success, self.root)
        control = dict(control, prompt=alternative)
        worker.env.block3.actor = object()
        worker.env.robot = SimpleNamespace(get_left_gripper_val=lambda: 0., get_right_gripper_val=lambda: 0.)
        args.chunks = 1
        with patch.dict(os.environ, OPENPI_PYTHON="unused"), patch("select.select", return_value=([1], [], [])), \
                patch("subprocess.Popen") as start, patch("time.sleep"), finish.record_placement(worker, folder):
            child = start.return_value.__enter__.return_value
            child.stdin, child.stdout, child.returncode = io.StringIO(), io.StringIO(json.dumps(control)), 0
            probe.run_policy(worker, self.spec, folder, args, fork, recovery=(20, alternative), control=control)
        report = finish.audit(folder, args.reset, control, alternative=alternative)
        self.assertEqual((report["mode"], report["reason"], worker.rows), ("place", "probe_limit", 672))
        with self.assertRaisesRegex(ValueError, "request or policy mismatch"):
            finish.audit(folder, args.reset, control)

    def test_placement_events_require_positive_impulse_and_open_commands_in_first_block(self):
        frame = probe.capture(Worker(self.spec), self.spec, self.root, 21)
        frame["env"].update(steps=672, physics_step=104)
        frame["objects_xyz_wxyz"]["block3"][1] = -0.031
        (self.root / "frame-21.json").write_text(json.dumps(frame))
        samples = [dict(step=step, row=672, command=[openness, 1.], contacts=contacts, table_impulse=impulse)
                   for step, openness, contacts, impulse in [
                       (101, 0.1, ["table"], 0.),
                       (102, 0.8, ["table"], 0.1),
                       (103, 0.9, ["table", "finger"], 0.1),
                       (104, 0.9, ["table"], 0.),
                       (105, 0.9, ["table"], 0.1)]]
        for sample, y in zip(samples, [-0.029, -0.032, -0.030, -0.031, -0.03]):
            sample["xyz"] = [0., y, 0.]
        log = self.root / "placement.jsonl"
        log.write_text("".join(json.dumps(s) + "\n" for s in samples))
        block = compare_placement.first_block(self.root)
        self.assertEqual(block["adjacent_abs_dy_mm"], [0., 31.])
        self.assertEqual(block["physics_added"], 4)
        self.assertEqual(block["blue_y_at_load_mm"], -32.)
        self.assertAlmostEqual(block["blue_y_change_after_load_mm"], 1.)
        events = block["first"]
        self.assertEqual(events["table_contact"]["step"], 101)
        self.assertEqual(events["table_load"]["step"], 102)
        self.assertEqual(events["both_open"]["step"], 103)
        self.assertIsNone(events["released_on_table"])
        samples[3]["table_impulse"] = 0.1
        log.write_text("".join(json.dumps(s) + "\n" for s in samples[:4]))
        events = compare_placement.first_block(self.root)["first"]
        self.assertEqual(events["released_on_table"], dict(row=672, step=104))
        log.write_text(json.dumps(samples[0]))
        with self.assertRaisesRegex(ValueError, "missing end"):
            compare_placement.first_block(self.root)

    def test_compare_placement_checks_both_processed_images_and_instruction_change(self):
        for mode in ("task", "place"):
            folder = self.root / mode
            folder.mkdir()
            probe.write_json(folder / "finish.json", {})
            probe.write_json(self.root / f"control-{mode}.json", {})
        reply = dict(images={"head": "same"}, token_sha256="original", seed=62,
                     actions=np.zeros((32, 14)).tolist())
        probe.write_json(self.root / "task/reply-20.json", reply)
        path = self.root / "place/reply-20.json"
        with patch.object(finish, "verify_source"), patch.object(finish, "placement_prompt", return_value="place"), \
                patch.object(finish, "audit", return_value={}), patch.object(compare_placement, "first_block",
                    return_value=dict(adjacent_abs_dy_mm=[10., 31.])):
            args = (self.root,) * 5
            for change in ({}, dict(token_sha256="place", images={"head": "different"})):
                path.write_text(json.dumps(dict(reply, **change)))
                with self.assertRaisesRegex(ValueError, "processed images"):
                    compare_placement.compare(*args)
            reply["token_sha256"] = "place"
            reply["actions"][0][6] = 0.25
            path.write_text(json.dumps(reply))
            result = compare_placement.compare(*args)
            self.assertEqual(result["prediction"]["gripper_max"], 0.25)
            self.assertEqual(result["prediction"]["joint_max_rad"], 0.)

    def test_open_branch_step_limit_and_truncated_last_chunk(self):
        worker, folder, args, fork, control = self.finish_fixture("open")
        worker.env_state = lambda: dict(self.spec, steps=worker.rows, physics_step=worker.steps,
                                        success=False, done=worker.rows == 1200)
        worker.env.block3.actor = object()
        worker.env.robot = SimpleNamespace(get_left_gripper_val=lambda: 0., get_right_gripper_val=lambda: 0.)
        stream = io.StringIO("".join(json.dumps(dict(control, frame=f"frame-{i}.npz", seed=42+i)) + "\n"
                                    for i in range(20, 38)))
        with patch.dict(os.environ, OPENPI_PYTHON="unused"), patch("select.select", return_value=([1], [], [])), \
                patch("subprocess.Popen") as start, patch("time.sleep"), finish.record_placement(worker, folder):
            child = start.return_value.__enter__.return_value
            child.stdin, child.stdout, child.returncode = io.StringIO(), stream, 0
            probe.run_policy(worker, self.spec, folder, args, fork, recovery=(20, recovery.PROMPTS["open"]),
                             control=control)
        result = finish.audit(folder, args.reset, control, "open")
        self.assertFalse(result["success"])
        self.assertEqual(result["rows_added"], 560)
        self.assertEqual([c["row"] for c in result["chunks"][-2:]], [1184, 1200])
        self.assertIsNone(result["placement"]["first_table_step"])
        self.assertIsNone(compare_placement.first_block(folder)["blue_y_change_after_load_mm"])
        with self.assertRaisesRegex(ValueError, "request or policy mismatch"):
            finish.audit(folder, args.reset, control, "recover")

    def test_original_task_replanned_until_early_success(self):
        folder = self.simulate("task", 3, succeeds=True)
        data = review.review(folder)
        self.assertEqual(data["summary"]["rows"], 34)
        self.assertTrue(data["summary"]["success"])
        self.assertEqual([row["instruction"] for row in data["timeline"][1:]],
                         [self.spec["instruction"]] * 2)
        self.assertFalse((folder / "request-2.json").exists())

    def test_motion_replay_only_exports_verified_block(self):
        source = self.simulate("task")
        out = self.root / "motion"
        out.mkdir()
        worker = Worker(self.spec)
        judge = worker.env.check_success
        replay_motion.replay(worker, self.spec, source, out, 2)
        self.assertIs(worker.env.check_success, judge)
        samples = pair.read(out / "motion.json")
        self.assertEqual([s["step"] for s in samples], list(range(33, 65)))
        self.assertEqual(samples[-1]["row"], 64)
        self.assertEqual(samples[-1]["xyz_m"]["block3"], [0., 0., 0.])
        drift = self.root / "drift"
        drift.mkdir()
        path = source / "frame-2.json"
        frame = pair.read(path)
        frame["rgb"]["head"] = "changed"
        path.write_text(json.dumps(frame))
        with self.assertRaisesRegex(ValueError, "replay drift"):
            replay_motion.replay(Worker(self.spec), self.spec, source, drift, 2)
        self.assertFalse((drift / "motion.json").exists())

    def test_caps_and_exclusion(self):
        for case, n in (("B01", 38), ("C01", 25)):
            spec = cases.select(case)
            self.assertEqual(len(probe.fixed_plan(spec, "task", None)), n)
            for count in (0, True, n + 1):
                with self.assertRaises(ValueError):
                    probe.fixed_plan(spec, "a", count)
        with patch("sys.argv", ["probe", "--reference", "ref", "--out", "out", "--brain-site",
                                "site", "--fixed-prompt", "task"]), patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                probe.main()

    def test_html_and_comparison(self):
        a, b = self.simulate("a"), self.simulate("b", value=0.25)
        out = self.root / "review"
        with patch("sys.argv", ["review", "--run", str(a), "--against", str(b), "--out", str(out)]), \
                patch("builtins.print"):
            review.main()
        report = pair.read(out / "review.json")
        self.assertEqual(report["runs"][0]["summary"]["stop"], "probe_limit")
        self.assertEqual(report["comparison"]["b_minus_a_mm"][0]["objects"]["block1"]["left_mm"], -250.)
        self.assertEqual((out / "index.html").read_text(encoding="utf8").count("data:image/png;base64,"), 18)

    def test_no_change_is_a_valid_observation(self):
        a, b = self.simulate("a"), self.simulate("b")
        result = review.compare(a, b, review.review(a), review.review(b))
        self.assertEqual(result["first_block_delta"]["joint_max_rad"], 0)

    def test_no_cross_reset_comparison(self):
        a, b = self.simulate("a"), self.simulate("b")
        path = b / "frame-0.json"
        record = pair.read(path)
        record["objects_xyz_wxyz"]["block2"][0] += 0.01
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "replay drift"):
            review.compare(a, b, review.review(a), review.review(b))

    def test_reject_prompt_drift_and_extra_dispatch(self):
        folder = self.simulate("task")
        path = folder / "request-1.json"
        original = pair.read(path)
        path.write_text(json.dumps(dict(original, prompt="different")))
        with self.assertRaisesRegex(ValueError, "wrong fixed"):
            review.review(folder)
        path.write_text(json.dumps(original))
        probe.write_json(folder / "request-2.json", original)
        with self.assertRaisesRegex(ValueError, "history"):
            review.review(folder)

    def test_incomplete_stop_is_not_failure(self):
        folder = self.simulate("task")
        (folder / "STOP").write_text('{"cause":"deadline"}')
        with self.assertRaisesRegex(ValueError, "terminal evidence"):
            review.review(folder)

    def brain_fixture(self, interrupted):
        folder = self.simulate("a", chunks=1)
        (folder / "fixed.json").unlink()
        if interrupted:
            (folder / "terminal.json").unlink()
            (folder / "STOP").unlink()
        else:
            (folder / "STOP").write_text('{"cause":"brain_stop"}')
        probe.write_json(folder / "session.json", dict(session="s", model="G"))
        reply = pair.read(folder / "reply-0.json")
        previous = dict(instruction=reply["prompt"], token_sha256=reply["token_sha256"],
                        executed_rows=32, physics_steps=32)
        for i in (0, 1):
            items = review.brain.content(self.spec, folder, i, previous if i else None)
            probe.write_json(folder / f"input-{i}.json", dict(sessionId="s", requestId=str(i), content=items))
            probe.write_json(folder / f"accepted-{i}.json", dict(accepted=True))
            message = items[:1]
            for item in items[1:]:
                png = base64.b64decode(item["data"])
                h = hashlib.sha256(png).hexdigest()
                path = self.root / h[:2] / h
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(png)
                message.append(dict(type="image", attachment=dict(name=item["name"], mediaType="image/png",
                                                                   attachmentId="sha256:" + h)))
            events = [dict(type="turn/start", data=dict(turn=i)), dict(type="user/message", data=dict(content=message))]
            if i and interrupted:
                reason = dict(kind="error", error=dict(message='422: {"type":"budget_exceeded"}'))
            else:
                decision = dict(frame=i, op="stop" if i else "execute", instruction="" if i else reply["prompt"])
                probe.write_json(folder / f"decision-{i}.json", decision)
                answer = dict(source=dict(kind="model", model="G"), content=[dict(type="text", text=json.dumps(decision))])
                events.append(dict(type="assistant/message", data=dict(turn=i, message=answer)))
                reason = dict(kind="completed")
            events.append(dict(type="turn/end", data=dict(turn=i, reason=reason)))
            probe.write_json(folder / f"events-{i}.json", events)
        return folder

    def test_task_and_brain(self):
        task = self.simulate("task")
        brain = self.brain_fixture(False)
        result = review.compare(task, brain, review.review(task), review.review(brain, self.root, 2))
        self.assertTrue(result["diagnostic_only"])

    def test_replay_reconstructs_refused_input_without_motion_or_old_decisions(self):
        source = self.brain_fixture(True)
        out = self.root / "replay"
        _, previous, items, record = decision_probe.prepare(
            source, 1, out, objects=self.root, chunks=2, interrupted=True)
        self.assertEqual(items, pair.read(source / "input-1.json")["content"])
        self.assertEqual(previous["executed_rows"], 32)
        self.assertFalse(record["final"])
        self.assertEqual({p.name for p in out.iterdir()}, {"frame-1.json", "frame-1.npz", "probe.json"})
        self.assertNotIn("objects_xyz_wxyz", items[0]["text"])
        with self.assertRaises(FileExistsError):
            decision_probe.prepare(source, 1, out, objects=self.root, chunks=2, interrupted=True)

    def test_replay_fixed_early_success(self):
        source = self.simulate("task", 3, succeeds=True)
        _, previous, items, record = decision_probe.prepare(source, 2, self.root / "terminal")
        self.assertTrue(record["final"])
        self.assertEqual(previous["executed_rows"], 2)
        self.assertIn("terminal observation", items[0]["text"])
        with self.assertRaisesRegex(ValueError, "outside audited prefix"):
            decision_probe.prepare(source, 3, self.root / "past-end")

    def test_budget_failure_only_shows_executed_prefix(self):
        brain = self.brain_fixture(True)
        data = review.review(brain, self.root, 2, interrupted=True)
        self.assertEqual(data["summary"]["outcome"], "interrupted")
        self.assertNotIn("success", data["summary"])
        self.assertEqual(len(data["timeline"]), 2)
        self.assertEqual(data["timeline"][-1]["rows"], 32)

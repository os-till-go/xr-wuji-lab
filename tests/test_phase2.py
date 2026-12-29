"""Phase 2 plan and policy input checks. No server, checkpoint or simulator required."""
import hashlib
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

import cases
from experiments.phase2 import preflight
from sim_episode import rgb_digest
from verify_xr_pipeline import TARGETS


class Plan(unittest.TestCase):
    def test_rotation_and_instructions(self):
        report = preflight.check_plan()
        self.assertEqual(report["trials"], 40)
        self.assertEqual(report["batch_sizes"], [8, 32])
        self.assertEqual(report["first_batch"][0], "B01_G-P")
        self.assertEqual(report["first_batch"][-1], "C01_G-P")
        self.assertEqual(report["instruction_sha256"]["C01"], cases.select("C01")["instruction_sha256"])

    def test_reject_changed_pair_or_seed(self):
        table = preflight.PLAN.read_text()
        with TemporaryDirectory() as temp:
            path = Path(temp) / "plan.csv"
            for wrong in [table.replace("100000", "100001", 1), table.replace("G-P,GPT", "G-P,RUA-R1", 1),
                          table.replace("C01_G-P", "C01_R-P"), table.replace(",2,B02_", ",1,B02_"),
                          table.replace(",planned", ",passed", 1), table + table.splitlines()[1]]:
                path.write_text(wrong)
                with self.assertRaises(ValueError):
                    preflight.check_plan(path)


@unittest.skipUnless(find_spec("yaml"), "XR platform requires PyYAML")
class Interface(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        artifacts = self.folder / "artifacts"
        (artifacts / "responses").mkdir(parents=True)
        ref = dict(cases.select("B01"), arms={}, reset_camera_rgb_sha256={})
        samples = []
        for key in sorted(TARGETS):
            name, cap = key.rsplit(".", 1)
            sample = dict(target=dict(instance_id=name, capability=cap), timestamp_unix_ns="1",
                          clock_id="runtime:unix", timestamp_source="computed")
            samples.append(sample)
            if name.startswith("arm."):
                side = name.split(".")[1]
                sample["values"] = ref["arms"][side] = dict(episode_id="0", simulation_step=0, end_pose=[0.] * 7,
                                                            joints_pos=list(range(6)), gripper=0.8)
                sample["semantics"] = dict(joint_names=list("abcdef"))
            elif cap == "rgb":
                image = artifacts / (name + ".png")
                Image.new("RGB", (4, 3), name.count("_")).save(image)
                sample["path"] = "/not-on-this-host/" + image.name
                view = "head" if name == "camera.front" else name.split(".")[1]
                ref["reset_camera_rgb_sha256"][view] = rgb_digest(image.read_bytes())
            elif key == "environment.state":
                sample["values"] = dict(episode_id="0", simulation_step=0, physics_step=0, steps=0, done=False,
                                        task=ref["task"], seed=ref["seed"], step_limit=ref["step_limit"])
        (self.folder / "reference.json").write_text(json.dumps(ref))
        data = json.dumps(dict(samples=samples)).encode()
        self.response = artifacts / "responses" / (hashlib.sha256(data).hexdigest() + ".json")
        self.response.write_bytes(data)

    def probe(self):
        return subprocess.run([sys.executable, "-m", "experiments.phase2.preflight", "--run", str(self.folder)],
                              cwd=preflight.PLAN.parents[2], capture_output=True, text=True, timeout=20)

    def test_raw_state_rejected_but_control_encoded(self):
        result = self.probe()
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["trials_started"], 0)
        self.assertIn("gripper_native", report["replay"]["original_encoding_error"])
        control = report["replay"]["synthetic_gripper_control"]
        self.assertEqual(control["images_chw"]["cam_right_wrist"], [3, 3, 4])
        self.assertFalse(report["openpi"]["compatible"])
        self.assertIn("joint_policy_contract_missing", report["openpi"]["reasons"])
        self.assertEqual(report["openpi"]["synthetic_planned_steps"], {"default": 125, "template": 10})

    def test_reject_changed_source(self):
        self.response.write_bytes(self.response.read_bytes() + b" ")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("digest mismatch", result.stderr)

    def test_reject_wrong_reset_pixels(self):
        Image.new("RGB", (4, 3), "green").save(self.folder / "artifacts/camera.front.png")
        result = self.probe()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reset RGB mismatch", result.stderr)

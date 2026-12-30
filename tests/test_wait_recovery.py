"""Exercise the one-shot B01 queue without using a real GPU or simulator."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest


class RecoveryQueue(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        (self.out / "controls").mkdir()
        (self.out / "controls/summary.json").write_text("{}")
        self.command("nvidia-smi", """
case "$*" in
  *--query-gpu=index*) printf '0\\n1\\n2\\n' ;;
  *--query-compute-apps*) if [ "$2" = 0 ]; then echo 1234; fi ;;
  *--query-gpu=memory.free*) if [ "$2" = 1 ]; then echo 300; else echo 24000; fi ;;
esac""")
        self.command("sleep", "true")
        self.command("sim", """
mode=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode) mode=$2 ;;
    --sim-write) mkdir "$OUT/$mode"; echo '{}' > "$OUT/$mode/recovery.json" ;;
  esac
  shift
done
echo "$mode-$CUDA_VISIBLE_DEVICES" >> "$OUT/calls"
""")

    def command(self, name, body):
        cmd = self.out / name
        cmd.write_text("#!/bin/sh\nset -eu\n" + body)
        cmd.chmod(0o700)

    def queue(self, *args, seconds=60):
        env = dict(os.environ, OUT=str(self.out), PATH=str(self.out) + os.pathsep + os.environ["PATH"],
                   ROBOTWIN_PYTHON="sim", OPENPI_PYTHON="unused", ROBOTWIN_ROOT="unused", LONG_B="unused",
                   OBJECTS="unused", PI_CHECKPOINT="unused", START_BEFORE=str(int(time.time()) + seconds))
        script = Path(__file__).resolve().parents[1] / "experiments/phase2/wait_recovery.sh"
        return subprocess.run(["bash", script, *args], env=env, capture_output=True, timeout=5).returncode

    def test_only_idle_gpu_and_no_redispatch(self):
        self.assertEqual(self.queue("--sim-write"), 0)
        self.assertEqual(self.queue("--sim-write"), 0)
        calls = (self.out / "calls").read_text().splitlines()
        self.assertEqual(calls, ["recover-2", "recover-", "open-2", "open-", "task-2", "task-",
                                 "recover-", "open-", "task-"])
        self.assertEqual(len((self.out / "motion.sha256").read_text().splitlines()), 3)

    def test_stop_deadline_and_partial_log(self):
        self.assertEqual(self.queue(), 2)
        self.assertEqual(self.queue("--sim-write", seconds=-1), 3)
        (self.out / "STOP").touch()
        self.assertEqual(self.queue("--sim-write"), 3)
        (self.out / "recover.log").touch()
        self.assertEqual(self.queue("--sim-write"), 4)
        self.assertFalse((self.out / "calls").exists())

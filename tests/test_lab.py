import asyncio
import os
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import inventory
import lab


class TestLab(unittest.TestCase):
    def test_upstreams(self):
        lab.check_sources()
        self.assertGreater(asyncio.run(lab.mock_probe())['rgb_png_bytes']['camera'], 0)
        self.assertEqual(lab.pose_probe()['pose_check'], 'pass')

    def test_sim_only(self):
        from rap.server import main
        import sys
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'envs').mkdir()
            (root / 'task_config').mkdir()
            for rel in ['envs/_base_task.py', 'envs/example.py', 'task_config/demo_clean.yml',
                        'task_config/_camera_config.yml', 'task_config/_embodiment_config.yml']:
                (root / rel).touch()
            args = Namespace(task='example', config='demo_clean', seed=12, device='cuda:0')
            with patch.dict(os.environ, ROBOTWIN_ROOT=temp, ROBOTWIN_PYTHON=sys.executable):
                command = lab.twin_args(args, root)
                self.assertEqual(command[command.index('--adapter') + 1], 'robotwin')
                self.assertIn('127.0.0.1:50055', command)
                # Parse the pinned upstream CLI without starting a worker.
                from unittest.mock import AsyncMock
                with patch.object(sys, 'argv', ['rap', *command[3:], '--read-only']), \
                     patch('rap.server.serve', new_callable=AsyncMock) as serve:
                    main()
                    self.assertTrue(serve.call_args.args[0].read_only)
                args.task = '../other'
                with self.assertRaises(SystemExit):
                    lab.twin_args(args, root)

    def test_local_inventory(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ['norm_stats.json', 'pi05_server.py', 'model.safetensors',
                         '.env', 'secret_keys.pt', 'auth_token.jsonl']:
                (root / name).touch()
            result = inventory.scan(root)
            self.assertEqual(result['paths']['weights'], ['model.safetensors'])
            self.assertEqual(result['paths']['transforms'], ['norm_stats.json'])
            self.assertEqual(result['paths']['evidence'], [])
            self.assertEqual(result['paths']['policy'], ['pi05_server.py'])

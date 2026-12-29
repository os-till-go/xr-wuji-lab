"""Local CPU checks and simulation launchers. No physical device backend."""
import argparse
from cases import cases, select
import asyncio
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
XR = ROOT / 'vendor/xr-harness'
HEXA = ROOT / 'vendor/HexaShell'
RAP = XR / 'rap-runtime/src'
PINS = {
    XR: '4156958d06ce5a6acf6c74662d5933430df7d534',
    HEXA: '56444f0e59a9412d17a964624063c5040d7b53c6',
}
sys.path[:0] = [str(RAP), str(HEXA)]


def check_pin(source):
    revision = PINS[source]
    if not (source / '.git').exists():
        raise SystemExit(f'Missing {source.name}. Run git submodule update --init --depth 1')
    head = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
    if head != revision:
        raise SystemExit(f'{source.name}: expected {revision}, found {head}')


def check_sources():
    if sys.version_info < (3, 11):
        raise SystemExit('Use Python 3.11+')
    for source in PINS:
        check_pin(source)
    for target in [RAP / 'rap/server.py', HEXA / 'hexashell/assets/fr3.urdf',
                   XR / 'xr-brain/README.md', XR / 'xr-cerebellum/README.md']:
        if not target.is_file():
            raise SystemExit(f'Incomplete checkout: {target}')


def pose_probe():
    import numpy as np
    from rap.adapters.pose import matrix
    from rap.spatial_transform import quaternion_from_euler
    from hexashell.geometry import homogeneous, rpy
    from hexashell.real.franka.arm import Fr3, READY_Q
    from hexashell.real.franka.planner import solve

    angles = [0.2, -0.3, 0.4]
    xyz = [0.4, -0.1, 0.35]
    native = matrix([*xyz, *quaternion_from_euler(angles)])
    ref = homogeneous(rpy(*angles), xyz)
    np.testing.assert_allclose(native, ref, atol=1e-9)
    # Synthetic nominal FR3 with stock gripper, never a Wuji calibration.
    arm = Fr3()
    target = arm.tcp(np.array(READY_Q))
    target[2, 3] += 0.01
    solution = solve(arm, target, np.array(READY_Q))
    if not solution.reached or solution.problems or not arm.within_limits(solution.q):
        raise RuntimeError(f'Offline IK failed: {solution}')
    return {'pose_check': 'pass', 'fr3_ik_error_m': float(solution.pos_err)}


async def observe(client, cameras):
    from rap.protocol import rap_pb2 as pb
    desc = await client.describe(timeout=15)
    targets = [pb.TargetRef(instance_id=name, capability='rgb') for name in cameras]
    stream = client.read(pb.ReadRequest(targets=targets), timeout=60)
    try:
        frame = await stream.read()
        data = {s.target.instance_id: s.data for s in frame.samples}
        if set(data) != set(cameras) or not all(b.startswith(b'\x89PNG') for b in data.values()):
            raise RuntimeError('Missing or invalid RGB samples')
        return {'capabilities': len(desc.capabilities),
                'rgb_png_bytes': {name: len(blob) for name, blob in data.items()}}
    finally:
        stream.cancel()


async def mock_probe():
    from rap.adapters.mock import MockAdapter
    from rap.client import Client
    from rap.runtime import Runtime
    from rap.server import start_server
    mock = MockAdapter()
    runtime = Runtime(mock.capabilities, mock, mock, devices=mock.devices)
    server, port = await start_server(runtime, bind='127.0.0.1:0')
    try:
        async with Client(f'127.0.0.1:{port}') as client:
            return await observe(client, ['camera'])
    finally:
        await server.stop(0)
        await runtime.close()


def twin_args(args, out):
    root = Path(os.environ.get('ROBOTWIN_ROOT', '')).expanduser()
    py = Path(os.environ.get('ROBOTWIN_PYTHON', '')).expanduser()
    if not root.is_absolute() or not py.is_absolute() or not py.is_file():
        raise SystemExit('Set absolute ROBOTWIN_ROOT and ROBOTWIN_PYTHON paths')
    if not all(re.fullmatch('[A-Za-z0-9_]+', x) for x in [args.task, args.config]):
        raise SystemExit('Use bare task/config names')
    for file in ['envs/_base_task.py', f'envs/{args.task}.py',
                 f'task_config/{args.config}.yml', 'task_config/_camera_config.yml',
                 'task_config/_embodiment_config.yml']:
        if not (root / file).is_file():
            raise SystemExit(f'Missing RoboTwin file: {file}')
    return [sys.executable, '-m', 'rap.server', '--adapter', 'robotwin',
            '--bind', '127.0.0.1:50055', '--runtime-id', 'wuji-lab-sim',
            '--output', str(out), '--robotwin-root', str(root), '--robotwin-python', str(py),
            '--robotwin-task', args.task, '--robotwin-config', args.config,
            '--robotwin-seed', str(args.seed), '--device', args.device]


def prepare_sim(args, spec, out):
    """Run isolated diagnostics. No model calls or writes to a pre-existing endpoint."""
    import socket
    from sim_watch import memory
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 50055))
    print(f"Host available KiB: {memory()}. Running private RoboTwin probes.", flush=True)
    subprocess.run([sys.executable, str(ROOT / "lab.py"), "check"], check=True, cwd=ROOT)
    reference = None
    for mode in ("joint", "lift"):
        folder = out / mode
        subprocess.run([sys.executable, str(ROOT / "motion_probe.py"), mode,
                        "--case", spec["case"], "--planner", args.planner, "--device", args.device,
                        "--out", str(folder), "--sim-write", "--quiet",
                        *(["--xr-helper"] if mode == "lift" else [])], check=True, cwd=ROOT)
        result = json.loads((folder / "diagnosis.json").read_text(encoding="utf8"))
        if result.get("passed") is not True:
            raise RuntimeError(f"{mode} diagnostic failed")
        reset = json.loads((folder / "reset.json").read_text(encoding="utf8"))
        if reference is not None and reference != reset:
            raise RuntimeError("initial views or arms changed between probes")
        reference = reset
    (out / "reference.json").write_text(json.dumps({**spec, **reference}), encoding="utf8")
    print(f"Read status with: {sys.executable} sim_watch.py {out}", flush=True)


def launch_monitored(command, env, out, spec, args):
    """Start the private worker first. Release the prompt only after readiness."""
    from sim_watch import check_window, request_stop
    with subprocess.Popen(command, cwd=ROOT, env=env) as server:
        try:
            until = time.monotonic() + 930
            while not (out / "rap_listening").is_file():
                if server.poll() is not None or time.monotonic() >= until:
                    raise RuntimeError("RoboTwin failed to start; inspect worker.log")
                time.sleep(.25)
            deadline = int((out / "reset_verified").read_text(encoding="ascii"))
            check_window(out, deadline)
            if server.poll() is not None:
                raise RuntimeError("simulator exited after reset")
            if args.platform_python:
                # Keep the caller's platform environment, separate from the staged RAP import path.
                with (out / "platform-check.jsonl").open("x", encoding="utf8") as log:
                    subprocess.run([args.platform_python, str(ROOT / "check_rap_pair.py"), "--strict"],
                                   cwd=ROOT, check=True, timeout=240, stdout=log)
                if server.poll() is not None or (out / "STOP").exists():
                    raise RuntimeError("simulator stopped during preflight")
                check_window(out, deadline)
                (out / "platform_verified").touch(exist_ok=False)
                print("Verified direct, platform and idle gateway reads.", flush=True)
            else:
                print("Platform not probed. Verify the local simulator and idle gateway in XR.", flush=True)
            print("Submit once in a fresh XR simulation session:", flush=True)
            print(spec["instruction"], flush=True)
            return server.wait()
        finally:
            if server.poll() is None:
                request_stop(out, "launcher_exit")
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(required=True, dest='action')
    cmd.add_parser('check')
    cmd.add_parser('cases', help='Show sorting and packing instructions without starting RAP')
    twin = cmd.add_parser('robotwin')
    twin.add_argument('--case', help='B01..B05 (default B01), C01..C05')
    twin.add_argument('--task')
    twin.add_argument('--config')
    twin.add_argument('--seed', type=int)
    twin.add_argument('--planner', choices=['mplib_RRT', 'curobo'],
                      default=os.environ.get('ROBOTWIN_PLANNER', 'mplib_RRT'))
    twin.add_argument('--device', default='cuda:0')
    twin.add_argument('--dry-run', action='store_true')
    twin.add_argument('--curobo-budget', action='store_true',
                      help='Stage a bounded private worker for RoboTwin Curobo paths')
    twin.add_argument('--sim-write', action='store_true', help='Enable actions in RoboTwin only')
    twin.add_argument('--continuous', action='store_true',
                      help='Check fresh starts and monitor one RoboTwin episode (requires --sim-write)')
    twin.add_argument('--motion-window-s', type=int,
                      help='Lock subsequent writes on replies this late (continuous only, default 30)')
    twin.add_argument('--episode-window-s', type=int, help='Seconds from verified reset (default 1200)')
    twin.add_argument('--platform-python', help='Absolute Python path with xrapi for live platform checks')
    dex = cmd.add_parser('dex')
    dex.add_argument('--task', choices=['hammer_nail', 'bimanual_photograph',
                                      'bimanual_microwave_cook'], default='hammer_nail')
    args = parser.parse_args()
    if args.action == 'cases':
        check_pin(HEXA)
        print(json.dumps(cases(), indent=2, ensure_ascii=False))
        return
    check_sources()
    if args.action == 'check':
        report = {'mode': 'mock+offline', **asyncio.run(mock_probe()), **pose_probe()}
        print(json.dumps(report, indent=2))
        return
    if args.action == 'robotwin':
        try:
            spec = select(args.case, args.task, args.config, args.seed)
        except ValueError as exc:
            parser.error(str(exc))
        if args.planner not in ('mplib_RRT', 'curobo'):
            parser.error('unsupported ROBOTWIN_PLANNER')
        if args.continuous and (not args.sim_write or not spec.get("case")):
            parser.error('--continuous requires --sim-write and a known sorting or packing case')
        if args.motion_window_s is not None and (not args.continuous or not 1 <= args.motion_window_s < 300):
            parser.error('--motion-window-s requires --continuous and 1..299 seconds')
        if args.episode_window_s is not None and (not args.continuous or args.episode_window_s < 1):
            parser.error('--episode-window-s requires --continuous and positive seconds')
        if args.platform_python is not None:
            py = Path(args.platform_python)
            if not args.continuous or not py.is_absolute() or not py.is_file():
                parser.error('--platform-python needs --continuous and an absolute interpreter path')
        if args.continuous:
            args.motion_window_s = args.motion_window_s or 30
            args.episode_window_s = args.episode_window_s or 1200
        vars(args).update(spec)
        if not args.continuous or args.dry_run:
            print(json.dumps(dict(**spec, planner=args.planner), ensure_ascii=False), file=sys.stderr)
    out = ROOT / 'runs' / f'{args.action}-{args.task}-{time.time_ns()}'
    env = os.environ.copy()
    if args.action == 'robotwin':
        env['ROBOTWIN_PLANNER'] = args.planner
        command = twin_args(args, out)
        if not args.sim_write:
            command.append('--read-only')
        env['PYTHONPATH'] = str(RAP)
        if args.dry_run:
            print(json.dumps(command))
            return
        cwd = ROOT
    else:
        py = Path(env.get('DEX_PYTHON', '')).expanduser()
        source = Path(env.get('DEXJOCO_X_ROOT', '')).expanduser()
        if not py.is_absolute() or not py.is_file() or not source.is_absolute() or not source.is_dir():
            raise SystemExit('Set DEX_PYTHON and source the DexJoCo-X env.sh first')
        command = [str(py), '-I', 'scripts/setup/smoke_dexjoco_x.py',
                   '--task', args.task, '--out', str(out)]
        cwd = HEXA
    if args.action == 'robotwin' and args.platform_python:
        subprocess.run([args.platform_python, str(ROOT / "check_rap_pair.py"), "--gateway-only"],
                       cwd=ROOT, check=True, timeout=60)
    out.mkdir(parents=True)
    print(f'Run directory: {out}', flush=True)
    if args.action == 'robotwin' and (args.continuous or args.curobo_budget or args.planner == 'mplib_RRT'):
        from sim_budget import stage
        env['PYTHONPATH'] = str(stage(RAP / 'rap', out / 'runtime'))
    meta = {**vars(args), 'versions': {p.name: v for p, v in PINS.items()}}
    (out / 'launch.json').write_text(json.dumps(meta, indent=2), encoding='utf8')
    if args.action == 'robotwin' and args.continuous:
        from sim_budget import monitor
        monitor(out / 'runtime', args.motion_window_s, episode_s=args.episode_window_s,
                require_platform=bool(args.platform_python))
        prepare_sim(args, spec, out)
        raise SystemExit(launch_monitored(command, env, out, spec, args))
    raise SystemExit(subprocess.call(command, cwd=cwd, env=env))


if __name__ == '__main__':
    main()

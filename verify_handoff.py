"""Exercise one XR ownership handoff on a fresh, private loopback simulator.

No external address, platform services, model prompt, arm commands or task queue.
Use the platform Python with PyYAML and the lab's CPU dependencies.
"""
import argparse
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import uuid

import lab
from sim_budget import monitor, stage


@contextmanager
def gateway_session(address, runtime_id, out, *, routed=False):
    """Own one private reservation. Observe Stop only during explicit release."""
    from execution.gateway import Connection, Gateway

    connection = Connection(address)
    gateway = Gateway(lambda: [address], connect=lambda _: connection)
    ipc = None
    try:
        backend = connection.backend
        desc = backend.negotiate()
        if desc.runtime_id != runtime_id or not desc.healthy or desc.busy:
            raise RuntimeError("private diagnostic runtime unavailable")
        if routed:
            from execution.ipc import Server
            ipc = Server(gateway)
            # Explicit endpoints avoid changing the process-wide controller.
            for server in ipc.servers:
                server.start()
            worker = ipc.worker_environment([address])
            owner = worker["CEREBELLUM_COMMAND_OWNER"]
            ipc.reserve_worker(owner)
            action, control, env = ipc.endpoints
            yield dict(owner=owner, token=worker["CEREBELLUM_COMMAND_TOKEN"],
                       command_endpoint=action, control_endpoint=control, env_endpoint=env)
        else:
            owner = runtime_id
            gateway.reserve(address, owner)
            yield None

        original = backend.stub.Write
        received = []

        # Observe the original unary_write iterator before Control translates it
        # to an empty 'stopped' branch. Preserve its cancellation behaviour.
        class Capture:
            def __init__(self, requests, **kwargs):
                self.call = original(requests, **kwargs)

            def __iter__(self):
                for event in self.call:
                    received.append(event)
                    yield event

            def cancel(self):
                return self.call.cancel()

        backend.stub.Write = Capture
        failures = ipc.revoke_worker(owner) if ipc else gateway.revoke_owner(owner)
        slot = gateway.snapshot(address)
        if failures or any(slot.values()):
            raise RuntimeError("handoff or idle proof missing")
        terminal, = received
        if (terminal.status != "succeeded" or terminal.event_type != "completed"
                or not terminal.request_id or not terminal.operation_id
                or [t.capability for t in terminal.targets] != ["stop"]):
            raise RuntimeError("missing terminal stop event")
        row = dict(request_id=terminal.request_id, operation_id=terminal.operation_id,
                   status=terminal.status, outcome=terminal.WhichOneof("outcome"),
                   stopped=terminal.HasField("stopped") or
                           (terminal.HasField("result") and terminal.result["stopped"] is True))
        (out / "client-stop.json").write_text(json.dumps(row))
        local = json.loads((out / "rap-stop.jsonl").read_text())
        if (not row["stopped"] or local.get("ownership_handoff") is not True
                or any(local.get(k) != v for k, v in row.items())):
            raise RuntimeError("server and client stop evidence differ")
    finally:
        # Gateway.close could request another Stop on an uncertain release.
        if ipc:
            for server in ipc.servers:
                server.stop(0).wait(3)
            for pool in ipc.pools:
                pool.shutdown(wait=False, cancel_futures=True)
        connection.close()


def release(port, runtime_id, out):
    with gateway_session(f"127.0.0.1:{port}", runtime_id, out):
        pass


async def verify(adapter, out):
    from rap.runtime import Runtime
    from rap.server import start_server

    runtime_id = "handoff-" + uuid.uuid4().hex
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id=runtime_id, env=adapter.env)
    server = None
    try:
        server, port = await start_server(runtime, bind="127.0.0.1:0")
        before = adapter.get_env_state(include_score=True)
        await asyncio.to_thread(release, port, runtime_id, out)
        after = adapter.get_env_state(include_score=True)
        if (not (out / "rap_stop_seen").is_file() or json.loads((out / "STOP").read_text())["cause"] != "rap_stop"
                or before["episode_id"] != after["episode_id"]
                or any(state[k] != 0 for state in (before, after) for k in ("physics_step", "steps"))
                or any(json.loads(line)["event"] != "ready" for line in (out / "motion.jsonl").read_text().splitlines())):
            raise RuntimeError("unexpected motion or missing stop marker")
    finally:
        if server:
            await server.stop(0)
        await runtime.close()


def prepare_adapter(out, reference_dir, *, case="B01"):
    """Set up one monitored simulator or a CPU-only test worker for diagnostics."""
    lab.check_sources()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = stage(lab.RAP / "rap", out / "runtime")
    monitor(root, 30)
    core = lab.XR / "xr-cerebellum/cerebellum"
    sys.path[:0] = [str(root), str(core / "platform"), str(core / "robot/src"), str(core / "robot_mcp/src")]
    os.environ["CEREBELLUM_DATA_ROOT"] = str(out / "platform")
    from rap.adapters.robotwin.adapter import RobotwinAdapter
    if Path(sys.modules[RobotwinAdapter.__module__].__file__).resolve().parents[3] != root:
        raise RuntimeError("expected the private monitored adapter")
    spec = lab.select(case)
    if reference_dir is not None:
        diagnosis = json.loads((reference_dir / "diagnosis.json").read_text())
        intent = json.loads((reference_dir / "intent.json").read_text())
        if (diagnosis.get("passed") is not True or diagnosis.get("builder") != "xr.move_to"
                or diagnosis.get("mode") != "lift" or any(intent.get(k) != v for k, v in spec.items())):
            raise ValueError(f"expected a matching {case} lift diagnostic")
        reset = json.loads((reference_dir / "reset.json").read_text())
        os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    else:
        import base64
        sys.path.insert(0, str(lab.ROOT / "tests"))
        from test_sorting import Worker
        from sim_episode import rgb_digest
        worker = Worker(spec)
        for arm in worker.arms.values():
            arm.update(episode_id=worker.state["episode_id"], simulation_step=worker.state["physics_step"])
        digest = rgb_digest(base64.b64decode(worker.png))
        reset = dict(arms=worker.arms, reset_camera_rgb_sha256=dict.fromkeys(
            ("head", "left_wrist", "right_wrist"), digest))
    reference = dict(**spec, arms=reset["arms"], reset_camera_rgb_sha256=reset["reset_camera_rgb_sha256"])
    (out / "reference.json").write_text(json.dumps(reference))
    if reference_dir is not None:
        adapter = RobotwinAdapter.launch(root=os.environ["ROBOTWIN_ROOT"], python=os.environ["ROBOTWIN_PYTHON"],
                                         task=spec["task"], config=spec["config"], seed=spec["seed"], log_dir=out)
    else:
        adapter = RobotwinAdapter(worker)
    return adapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sim-write", action="store_true", help="Use an isolated B01 simulator for Stop only")
    parser.add_argument("--reference", type=Path, help="Passed B01 XR lift probe directory")
    args = parser.parse_args()
    if args.sim_write != bool(args.reference):
        parser.error("real simulation requires both --reference and --sim-write")
    out = args.out.resolve()
    adapter = prepare_adapter(out, args.reference)
    asyncio.run(verify(adapter, out))
    summary = dict(diagnostic_only=True, worker="robotwin" if args.sim_write else "fixture",
                   handoff_stops=1, matched_receipt=True, gateway_released=True, physics_steps=0)
    (out / "summary.json").write_text(json.dumps(summary))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

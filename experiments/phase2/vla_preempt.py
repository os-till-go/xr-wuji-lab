"""Replay archived native π0.5 data through XR's VLA client on private loopback sockets."""
import argparse
import asyncio
import json
from io import BytesIO
from pathlib import Path
from threading import Event
import time
import uuid

import numpy as np
from PIL import Image

from experiments.phase2 import paired_replay, pi05_policy, robotwin_probe
from verify_handoff import gateway_session, prepare_adapter


def encode(record):
    state = {}
    for offset, side in zip((0, 7), robotwin_probe.SIDES):
        values = record["state"][offset:offset+7]
        state[side] = dict(joints_pos=values[:6].tolist(), gripper_native=float(values[6]))
    views = {}
    for key, name in zip(pi05_policy.CAMERAS, ("camera_front", "camera_left", "camera_right"), strict=True):
        stream = BytesIO()
        Image.fromarray(record["images"][key].transpose(1, 2, 0)).save(stream, format="PNG")
        views[name] = stream.getvalue()
    return state, views


def normalized(actions):
    values = actions.astype(np.float32)
    values[:, [6, 13]] = np.clip(values[:, [6, 13]], 0., 1.)
    return values


async def verify(spec, record, blocks, adapter, out):
    import websockets
    from cerebellum_robot import vla
    from rap.runtime import Runtime
    from rap.server import start_server

    first, second = pi05_policy.SUBGOALS[spec["case"]]
    state, views = encode(record)
    received = []
    closed = []
    cancel = Event()
    times = {}

    async def respond(socket):
        await socket.send(vla.openpi_packb({"model": "archived-pi05"}))
        payload = vla.openpi_unpackb(await socket.recv())
        index = len(received)
        if (payload["prompt"] != (first, first, second)[index]
                or not np.array_equal(payload["state"], record["state"].astype(np.float32))
                or any(not np.array_equal(payload["images"][key], rgb) for key, rgb in record["images"].items())):
            raise ValueError("different prompt, native state or camera data")
        received.append(index)
        if index == 1:
            times["received"] = time.monotonic_ns()
            cancel.set()
        else:
            actions = blocks["hold" if index == 0 else "switch"]
            await socket.send(vla.openpi_packb({"actions": actions}))
        await socket.wait_closed()
        closed.append(index)

    identity = "vla-probe-" + uuid.uuid4().hex
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id=identity, env=adapter.env)
    server = None
    try:
        server, rap_port = await start_server(runtime, bind="127.0.0.1:0")
        before = adapter.get_env_state(include_score=True)
        async with websockets.serve(respond, "127.0.0.1", 0) as ws:
            uri = f"ws://127.0.0.1:{ws.sockets[0].getsockname()[1]}"
            options = dict(views=views, state=state, transport_name="openpi-joint14",
                           isolated_connection=True, uri=uri, timeout_s=5)

            def client():
                with gateway_session(f"127.0.0.1:{rap_port}", identity, out, routed=True):
                    default = vla.infer_action_chunk(instruction=first, **options)
                    if not np.array_equal(default["actions"], normalized(blocks["hold"])[1:]):
                        raise ValueError("unexpected default action offset")
                    try:
                        vla.infer_action_chunk(instruction=first, skip_first_step=False,
                                               cancel_check=lambda: "switch" if cancel.is_set() else None, **options)
                    except vla.VLARequestPreempted:
                        times["preempted"] = time.monotonic_ns()
                    else:
                        raise ValueError("in-flight decision escaped cancellation")
                    replacement = vla.infer_action_chunk(instruction=second, skip_first_step=False, **options)
                    if not np.array_equal(replacement["actions"], normalized(blocks["switch"])):
                        raise ValueError("new instruction actions differ from archive")
                    return len(default["actions"]), len(replacement["actions"])

            default_rows, replacement_rows = await asyncio.to_thread(client)
        after = adapter.get_env_state(include_score=True)
        if (received != [0, 1, 2] or sorted(closed) != received or before != after
                or after["physics_step"] != 0 or after["steps"] != 0
                or paired_replay.read(out / "STOP")["cause"] != "rap_stop"
                or any(json.loads(row)["event"] != "ready" for row in (out / "motion.jsonl").read_text().splitlines())):
            raise ValueError("incomplete client exchange or unexpected simulation motion")
        return dict(case=spec["case"], frames_checked=len(received), source_rows=len(blocks["hold"]),
                    default_rows=default_rows, replacement_rows=replacement_rows,
                    cancel_ms=(times["preempted"] - times["received"]) / 1e6, matched_handoff=True,
                    physics_steps=0, diagnostic_only=True)
    finally:
        if server:
            await server.stop(0)
        await runtime.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    spec, _, blocks = paired_replay.load_pair(paired_replay.read(args.reference), args.probe, args.comparison)
    record = pi05_policy.observation(args.probe / "frame-1.npz", spec["instruction"])
    out = args.out.resolve()
    adapter = prepare_adapter(out, None, case=spec["case"])
    result = asyncio.run(verify(spec, record, blocks, adapter, out))
    robotwin_probe.write_json(out / "summary.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    main()

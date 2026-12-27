"""Isolated RAP end-to-end episode with a caller-supplied vision decision function."""
import asyncio
import json
import math
import os
from pathlib import Path

from google.protobuf.json_format import MessageToDict

from lab import RAP, check_sources
from rap.adapters.robotwin.adapter import RobotwinAdapter
from rap.client import Client
from rap.model import struct
from rap.protocol import rap_pb2 as pb
from rap.runtime import Runtime
from rap.server import start_server


def target(args, arms):
    side = args["arm"]
    if side not in ("left", "right"):
        raise ValueError("unknown arm")
    if args["operation"] == "translate":
        delta = args["delta"]
        if (not isinstance(delta, list) or len(delta) != 3
                or any(type(x) not in (int, float) for x in delta)
                or not 0 < math.hypot(*delta) <= .15):
            raise ValueError("invalid relative translation")
        pose = arms[side]["end_pose"].copy()
        if len(pose) != 7 or not all(map(math.isfinite, pose)):
            raise ValueError("invalid measured pose")
        pose[:3] = [p+d for p, d in zip(pose, delta)]
        return pb.WriteTarget(instance_id="arm." + side, capability="move_eef",
                              values=struct(dict(target_pose=pose, cmd_frame="world")))
    opening = args.get("opening")
    if (args["operation"] != "grip" or type(opening) not in (float, int)
            or not 0 <= opening <= 1):
        raise ValueError("invalid opening")
    return pb.WriteTarget(instance_id="hand.gripper." + side, capability="move_joints",
                          values=struct(dict(positions=[opening], duration_s=.6)))


def save(folder, name, data):
    with (folder / (name + ".json")).open("x", encoding="utf8") as file:
        json.dump(data, file, allow_nan=False)
        file.flush()
        os.fsync(file.fileno())


async def observe(client):
    targets = [pb.TargetRef(instance_id="arm."+k, capability="state") for k in ("left","right")]
    targets.append(pb.TargetRef(instance_id="camera.front", capability="rgb"))
    stream = client.read(pb.ReadRequest(targets=targets), timeout=60)
    try:
        frame = await stream.read()
    finally:
        stream.cancel()
    arms = {s.target.instance_id.split(".")[-1]: MessageToDict(s.values)
            for s in frame.samples if not s.data}
    png, = [s.data for s in frame.samples if s.data]
    if not png.startswith(b"\x89PNG") or set(arms) != {"left","right"}:
        raise ValueError("incomplete observation")
    return png, arms


async def play(client, adapter, decide, out, limit):
    history = []
    state = adapter.get_env_state(include_score=True)
    save(out,"initial",state)
    if state["physics_step"] or state["done"]:
        raise RuntimeError("expected a fresh simulation")
    for i in range(limit):
        png, arms = await observe(client)
        save(out,f"{i}-model-intent",dict(round=i))
        args = await asyncio.to_thread(decide, png, arms, history)
        command = target(args, arms)
        save(out,f"{i}-write-intent",args)
        request = pb.WriteInput(request_id=f"{out.name}-{i}", targets=[command])
        replies = [m async for m in client.write(iter([request]),timeout=120)]
        save(out,f"{i}-receipt",[MessageToDict(m) for m in replies])
        previous = state
        state = adapter.get_env_state(include_score=True)
        save(out,f"{i}-score",state)
        if state["episode_id"] != previous["episode_id"]:
            raise RuntimeError("episode changed")
        if not replies or replies[-1].status != "succeeded":
            break
        if state["physics_step"] <= previous["physics_step"]:
            raise RuntimeError("receipt without physics advance")
        history.append(args)
        if state["done"]:
            break
    return state


async def run(root, python, out, decide, *, seed=0, limit=6, device="cuda:0", curobo_budget=False):
    """Run the fixed hammer task. Only the local simulator can receive writes."""
    if not 1 <= limit <= 6:
        raise ValueError("one to six decisions")
    check_sources()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    save(out,"intent",dict(seed=seed, limit=limit, task="beat_block_hammer", device=device,
                           curobo_budget=curobo_budget))
    adapter_class = RobotwinAdapter
    if curobo_budget:
        from sim_budget import private_adapter
        adapter_class = private_adapter(RAP / "rap", out / "runtime")
    adapter = adapter_class.launch(root=root, python=python, task="beat_block_hammer",
                                   config="demo_clean", seed=seed, device=device, log_dir=out)
    runtime = Runtime(adapter.capabilities,adapter,adapter,devices=adapter.devices,
                      runtime_id=out.name,env=adapter.env,read_only=False)
    server = None
    try:
        server, port = await start_server(runtime,bind="127.0.0.1:0")
        async with Client(f"127.0.0.1:{port}") as client:
            await client.describe(timeout=20)
            return await play(client, adapter, decide, out, limit)
    finally:
        try:
            save(out,"final",adapter.get_env_state(include_score=True))
        finally:
            if server:
                await server.stop(0)
            await runtime.close()

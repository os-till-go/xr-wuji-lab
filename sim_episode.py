"""Isolated RAP end-to-end episode with a caller-supplied vision decision function."""
import asyncio
import hashlib
from io import BytesIO
from cases import select, verify_start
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


def rgb_digest(data):
    from PIL import Image
    with Image.open(BytesIO(data)) as image:
        rgb = image.convert("RGB")
        header = f"uint8{(rgb.height, rgb.width, 3)}".encode("ascii")
        return hashlib.sha256(header + rgb.tobytes()).hexdigest()


async def observe(client, output=None):
    targets = [pb.TargetRef(instance_id="arm."+k, capability="state") for k in ("left","right")]
    views = {"front": "head", "left_wrist": "left_wrist", "right_wrist": "right_wrist"}
    for camera in views if output else ["front"]:
        targets.append(pb.TargetRef(instance_id="camera." + camera, capability="rgb"))
    stream = client.read(pb.ReadRequest(targets=targets), timeout=60)
    try:
        frame = await stream.read()
    finally:
        stream.cancel()
    arms = {s.target.instance_id.split(".")[-1]: MessageToDict(s.values)
            for s in frame.samples if not s.data}
    images = {s.target.instance_id.split(".")[-1]: s.data for s in frame.samples if s.data}
    if (set(arms) != {"left","right"} or set(images) != (set(views) if output else {"front"})
            or not all(v.startswith(b"\x89PNG") for v in images.values())):
        raise ValueError("incomplete observation")
    if output:
        hashes = {}
        for key, name in views.items():
            data = images[key]
            hashes[name] = rgb_digest(data)
            with (output / f"reset-{name}.png").open("xb") as f:
                f.write(data)
        save(output, "reset", dict(arms=arms, reset_camera_rgb_sha256=hashes))
    return images["front"], arms


async def play(client, adapter, decide, out, limit, *, spec=None, initial_obs=None):
    history = []
    state = adapter.get_env_state(include_score=True)
    save(out,"initial",state)
    if state["physics_step"] or state["done"]:
        raise RuntimeError("expected a fresh simulation")
    for i in range(limit):
        png, arms = initial_obs if i == 0 and initial_obs else await observe(client)
        save(out, f"{i}-model-intent", dict(round=i, arms=arms, case=spec))
        args = await asyncio.to_thread(decide, png, arms, history)
        command = target(args, arms)
        save(out,f"{i}-write-intent",args)
        save(out,f"{i}-target",MessageToDict(command))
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


async def session(root, python, out, spec, operation, *, device, curobo_budget, **metadata):
    """One local simulator, one episode, no externally supplied RAP address."""
    check_sources()
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    save(out, "intent", dict(**spec, device=device, curobo_budget=curobo_budget,
                             planner=os.environ.get("ROBOTWIN_PLANNER", "mplib_RRT"), **metadata))
    adapter_class = RobotwinAdapter
    if curobo_budget or os.environ.get("ROBOTWIN_PLANNER") == "mplib_RRT":
        from sim_budget import private_adapter
        adapter_class = private_adapter(RAP / "rap", out / "runtime")
    adapter = adapter_class.launch(root=root, python=python, task=spec["task"],
                                   config=spec["config"], seed=spec["seed"], device=device, log_dir=out)
    runtime = Runtime(adapter.capabilities,adapter,adapter,devices=adapter.devices,
                      runtime_id=out.name,env=adapter.env,read_only=False)
    server = None
    try:
        server, port = await start_server(runtime,bind="127.0.0.1:0")
        async with Client(f"127.0.0.1:{port}") as client:
            await client.describe(timeout=20)
            state = adapter.get_env_state(include_score=True)
            save(out, "reset-state", state)
            verify_start(spec, state)
            obs = await observe(client, out)
            return await operation(client, adapter, obs)
    finally:
        try:
            import sys
            original = sys.exc_info()[1]
            try:
                save(out, "final", adapter.get_env_state(include_score=True))
            except Exception as exc:
                if original is None:
                    raise
                original.add_note(f"Final state unavailable: {exc!r}")
        finally:
            if server:
                await server.stop(0)
            await runtime.close()


async def run(root, python, out, decide, *, case=None, task=None, config=None, seed=None,
              limit=6, device="cuda:0", curobo_budget=False, pass_instruction=False):
    """Diagnostic replay only. With pass_instruction=True also pass instruction= to decide."""
    if not 1 <= limit <= 6:
        raise ValueError("one to six decisions")
    spec = select(case, task, config, seed)
    if pass_instruction and not spec.get("instruction"):
        raise ValueError("no evaluation instruction for this task/config/seed")

    async def execute(client, adapter, obs):
        from functools import partial
        callback = partial(decide, instruction=spec["instruction"]) if pass_instruction else decide
        return await play(client, adapter, callback, Path(out), limit, spec=spec, initial_obs=obs)

    return await session(root, python, out, spec, execute, device=device, curobo_budget=curobo_budget,
                         kind="diagnostic", limit=limit, pass_instruction=pass_instruction)

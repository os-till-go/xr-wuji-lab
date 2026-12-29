"""Interrupt the second motion on a fresh loopback B01 simulator. No external endpoint."""
import argparse
import asyncio
import json
from pathlib import Path
import uuid

from verify_handoff import prepare_adapter


def check_boundary(rows, stop, first, second, states):
    """An interrupted motion must have its own boundary and no borrowed verdict."""
    start, cut = [r for r in rows if r["event"] == "dispatch"]
    verdict, = [r for r in rows if r["event"] == "judgment"]
    reply, = [r for r in rows if r["event"] == "reply"]
    interrupted, = [r for r in rows if r["event"] == "interrupted"]
    locked, = [r for r in rows if r["event"] == "locked"]
    progress = [r for r in rows if r["event"] == "progress" and r["action"] == cut["action"]]
    if (not first or not second or first == second or stop["cause"] != "rap_stop" or not progress
            or start["request_id"] == cut["request_id"] or reply["rejected"] is not False
            or verdict["completion"] != "target_reached" or rows[-1] != locked
            or any(r["event"] not in ("interrupted", "locked") and r["mono_ns"] >= stop["mono_ns"]
                   for r in rows)
            or any(r["action"] != first for r in (start, verdict, reply))
            or any(r["action"] != second for r in (cut, interrupted, locked))
            or not start["mono_ns"] < verdict["mono_ns"] < reply["mono_ns"] < cut["mono_ns"]
            < progress[0]["mono_ns"] < stop["mono_ns"] <= interrupted["mono_ns"] <= locked["mono_ns"]
            or not verdict["step"] < progress[0]["step"] <= interrupted["step"]
            or len(states) != 2 or any(s["physics_step"] != interrupted["step"] or
                                       s["steps"] != 2 or s["episode_id"] != "0" for s in states)):
        raise ValueError("unconfirmed motion interruption")
    return dict(first_step=verdict["step"], observed_progress=progress[0]["step"],
                stopped_step=interrupted["step"], post_stop_steps=[s["physics_step"] for s in states],
                dispatches=2, post_stop_dispatches=0, diagnostic_only=True)


async def probe(adapter, out):
    from google.protobuf.json_format import MessageToDict
    from rap.client import Client
    from rap.model import struct
    from rap.protocol import rap_pb2 as pb
    from rap.runtime import Runtime
    from rap.server import start_server
    from sim_episode import observe, save
    from xr_tcp import lift_target

    def motion():
        return [json.loads(line) for line in (out / "motion.jsonl").read_bytes().split(b"\n")[:-1]]

    async def write(name, target):
        req = pb.WriteInput(request_id=uuid.uuid4().hex, targets=[target])
        save(out, name + "-intent", MessageToDict(req))
        events = [e async for e in client.write(iter([req]), timeout=35)]
        save(out, name + "-receipt", [MessageToDict(e) for e in events])
        final = events[-1]
        if final.request_id != req.request_id or not final.operation_id:
            raise RuntimeError("unmatched response")
        return final

    identity = "interrupt-" + uuid.uuid4().hex
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id=identity, env=adapter.env)
    server, port = await start_server(runtime, bind="127.0.0.1:0")
    try:
        async with Client(f"127.0.0.1:{port}") as client:
            desc = await client.describe(timeout=5)
            if desc.runtime_id != identity or desc.busy or not desc.healthy:
                raise RuntimeError("unexpected runtime")
            key, = [c for c in desc.capabilities if c.capability == "stop"]
            stop = pb.WriteTarget(instance_id=key.instance_id, capability="stop",
                                  values=struct({"reason": "isolated interrupt verification"}))
            _, arms = await observe(client)
            first = await write("left", lift_target(desc, arms, "left", "0", 0))
            if first.status != "succeeded":
                raise RuntimeError("first lift failed")
            state = adapter.get_env_state(include_score=True)
            _, arms = await observe(client)
            second = lift_target(desc, arms, "right", "0", state["physics_step"])
            async with asyncio.TaskGroup() as group:
                task = group.create_task(write("right", second))
                while not task.done():
                    if any(r["event"] == "progress" and r["action"] != first.operation_id for r in motion()):
                        break
                    await asyncio.sleep(.001)
                if task.done():
                    raise RuntimeError("missed in-flight interval")
                terminal = await write("stop", stop)
            cut = task.result()
            local = json.loads((out / "rap-stop.jsonl").read_text())
            if (terminal.status != "succeeded" or terminal.event_type != "completed"
                    or not (terminal.HasField("stopped") or
                            (terminal.HasField("result") and terminal.result["stopped"] is True))
                    or local["request_id"] != terminal.request_id or local["operation_id"] != terminal.operation_id
                    or local["stopped"] is not True or local["status"] != "succeeded"
                    or cut.status not in ("failed", "cancelled") or runtime.active or runtime.control_error):
                raise RuntimeError("unconfirmed Stop or active motion")
            states = [adapter.get_env_state(include_score=True)]
            await asyncio.sleep(1)
            states.append(adapter.get_env_state(include_score=True))
            save(out, "states", states)
            result = check_boundary(motion(), json.loads((out / "STOP").read_text()),
                                    first.operation_id, cut.operation_id, states)
            result.update(motion_status=cut.status, stop_status=terminal.status)
            save(out, "summary", result)
            print(json.dumps(result))
    finally:
        await server.stop(0)
        await runtime.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True, help="passed B01 XR lift")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sim-write", action="store_true", required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    asyncio.run(probe(prepare_adapter(out, args.reference), out))

"""Check XR default observations and one optional lift on a private loopback server."""
import argparse
import asyncio
import base64
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import uuid

from verify_handoff import gateway_session, prepare_adapter

CAMERAS = {"camera.front", "camera.left_wrist", "camera.right_wrist"}
TARGETS = {name + ".rgb" for name in CAMERAS} | {
    "arm.left.state", "arm.right.state", "hand.gripper.left.state", "hand.gripper.right.state",
    "robot.state", "environment.state", "environment.recording_frame",
}


def images(reply):
    feedback = reply.structuredContent["visual_feedback"]
    blocks = [item for item in reply.content if item.type == "image"]
    frames = feedback["frames"]
    if (feedback["status"] != "ready" or feedback["episode_id"] != "0" or len(blocks) != 3
            or len(frames) != 3 or {f["camera"] for f in frames} != CAMERAS):
        raise ValueError(f"missing XR pixels: {feedback.get('error')}")
    for item, frame in zip(blocks, frames):
        data = base64.b64decode(item.data, validate=True)
        if not data or item.mimeType != "image/jpeg" or hashlib.sha256(data).hexdigest() != frame["sha256"]:
            raise ValueError("XR image block mismatch")
    return {f["camera"]: f["sha256"] for f in frames}


def observation(samples, step):
    by_name = {s["target"]["instance_id"] + "." + s["target"]["capability"]: s for s in samples}
    clocks = {name: sample["clock_id"] for name, sample in by_name.items()}
    stamps = [int(s["timestamp_unix_ns"]) for s in samples]
    skew = (max(stamps) - min(stamps)) / 1e6
    if (set(by_name) != TARGETS or len(samples) != len(TARGETS)
            or set(clocks.values()) != {"runtime:unix"} or min(stamps) <= 0 or skew > 100
            or by_name["environment.recording_frame"]["timestamp_source"] != "computed"):
        raise ValueError("unexpected XR default targets or clocks")
    for name in ("arm.left.state", "arm.right.state", "environment.state"):
        state = by_name[name]["values"]
        if state["episode_id"] != "0" or state["simulation_step"] != step:
            raise ValueError(f"stale {name}")
    if by_name["environment.state"]["values"]["physics_step"] != step:
        raise ValueError("unexpected environment step")
    return dict(skew_ms=skew, clocks=clocks, step=step, first_ns=min(stamps), last_ns=max(stamps),
                left_pose=by_name["arm.left.state"]["values"]["end_pose"])


async def fixture_policy(tool):
    """Exercise the original policy entry points without granting motion."""
    async def preview(code):
        reply = await tool.run(dict(code="result = " + code, confirm_motion=False))
        if reply.structuredContent["motion_calls"] != 0:
            raise ValueError("unexpected policy motion")
        return reply

    seen = await preview("robo.observe()")
    observation(seen.structuredContent["result"]["samples"], 0)
    views = images(seen)
    # Two independent fixture inputs. Never edit or retry a rejected action.
    move = 'robo.move_to("left", [0, 0, 0.31], expected_episode_id="0", confirm_motion=False'
    unsupported = (await preview(move + ", position_tolerance_m=0.004)")).structuredContent
    if (unsupported["status"] != "failed" or unsupported["action_receipts"]
            or "position_tolerance_m" not in unsupported["error"] or "schema" not in unsupported["error"]):
        raise ValueError("expected rejection of the unsupported tolerance")
    default = (await preview(move + ")")).structuredContent
    receipt, = default["action_receipts"]
    if (default["status"] != "succeeded" or receipt["executed"] is not False
            or receipt["decision_feedback"]["kind"] != "preview_ready"):
        raise ValueError("unexpected default move preview")
    return dict(observe_images=len(views), explicit_tolerance="rejected", default_move="preview_ready",
                motion_calls=0)


async def pipeline(address, identity, out, command, routing):
    from cerebellum_robot import platform_observations
    from observations.service import Service
    from robot_toolset_mcp.config import McpConfig
    from robot_toolset_mcp.rap_client import RapClient
    from robot_toolset_mcp.rap_server import _register
    from robot_toolset_mcp.tool_access import tool_scope
    from robot_toolset_mcp.trajectory import Trajectory

    config = McpConfig("", "", "", "", rap_endpoint=address, artifact_dir=out / "artifacts",
                       log_path=out / "calls.jsonl", observation_timeout_s=5)
    client = RapClient(address, artifact_dir=config.artifact_dir)
    pool = Service(allowed=lambda: [address])
    platform_observations.install_local(pool)
    try:
        if client.description["runtime_id"] != identity:
            raise ValueError("unexpected runtime")
        client.require_platform_routing = routing is not None
        client.command_routing = routing
        client.state = platform_observations.Reader(address, client.state)
        trajectory = Trajectory(out / "trajectories", client.describe(), {})
        registered, _ = _register(client, config, None, trajectory)
        tools = {tool.name: tool for tool in registered}

        async def observe(phase, step):
            reply = await tools["robot_get_obs"].run({})
            facts = observation(reply.structuredContent["samples"], step)
            facts.update(images=3, jpeg_sha256=images(reply))
            (out / f"{phase}.json").write_text(json.dumps(facts))
            return facts

        allowed = ["robot_get_obs", "execute_action"]
        if command is None:
            allowed.extend(["robot_describe", "execute_policy"])
        with tool_scope(allowed, rollout=True):
            summary = dict(before=await observe("before", 0))
            if command is None:
                summary["fixture_policy"] = await fixture_policy(tools["execute_policy"])
            else:
                request_id = uuid.uuid4().hex
                args = dict(batches=[[command]], confirm_motion=True, request_id=request_id,
                            expected_episode_id="0")
                (out / "intent.json").write_text(json.dumps(args))
                reply = await tools["execute_action"].run(args)
                result = reply.structuredContent
                (out / "receipt.json").write_text(json.dumps(result))
                recording = result["result"]["recording"]
                feedback = result["decision_feedback"]
                if (result["request_id"] != request_id or result["status"] != "succeeded"
                        or result["action_id"] != recording["action_id"] or recording["episode_id"] != "0"
                        or feedback["kind"] != "arrival_confirmed" or feedback["interaction"] != "unverified"
                        or recording["physics_step"] != result["result"]["executed_steps"]):
                    raise ValueError("unmatched lift evidence")
                step = recording["physics_step"]
                terminal = images(reply)
                frames = result["visual_feedback"]["frames"]
                if (step <= 0 or result["visual_feedback"]["recording_id"] != recording["recording_id"]
                        or any(f["physics_step"] != step or f["sample_phase"] != "post_action" for f in frames)
                        or len({f["timestamp_unix_ns"] for f in frames}) != 1):
                    raise ValueError("unexpected terminal capture")
                after = await observe("after", step)
                measured = result["result"]["feedback"]["arm.left"]["end_pose"]
                if after["jpeg_sha256"] != terminal or after["left_pose"] != measured:
                    raise ValueError("post-action observation differs from terminal capture")
                summary.update(action_images=len(terminal), arrival=feedback["kind"], after=after,
                               interaction=feedback["interaction"], step=step,
                               capture_ns=int(frames[0]["timestamp_unix_ns"]),
                               lift_mm=1000 * (measured[2] - summary["before"]["left_pose"][2]))
            return summary
    finally:
        platform_observations.install_local(None)
        client.close()
        pool.close()


async def verify(adapter, out, lift, gateway):
    from rap.runtime import Runtime
    from rap.server import start_server
    from rap.client import Client
    from google.protobuf.json_format import MessageToDict
    from xr_tcp import lift_target

    identity = "xr-visual-" + uuid.uuid4().hex
    runtime = Runtime(adapter.capabilities, adapter, adapter, devices=adapter.devices,
                      runtime_id=identity, env=adapter.env)
    server = None
    try:
        server, port = await start_server(runtime, bind="127.0.0.1:0")
        address = f"127.0.0.1:{port}"
        command = None
        if lift:
            arms = json.loads((out / "reference.json").read_text())["arms"]
            async with Client(address) as client:
                target = lift_target(await client.describe(timeout=5), arms, "left", "0", 0)
                command = dict(instance_id=target.instance_id, capability=target.capability,
                               action=MessageToDict(target.values))

        def run():
            session = gateway_session(address, identity, out, routed=True) if gateway else nullcontext()
            with session as routing:
                return asyncio.run(pipeline(address, identity, out, command, routing))

        summary = await asyncio.to_thread(run)
        state = adapter.get_env_state(include_score=True)
        rows = [json.loads(line) for line in (out / "motion.jsonl").read_text().splitlines()]
        events = [r["event"] for r in rows]
        if (state["physics_step"] != summary.get("step", 0) or state["steps"] != int(lift)
                or events.count("dispatch") != int(lift) or events.count("reply") != int(lift)):
            raise ValueError("unexpected dispatch or physical step count")
        if lift:
            receipt = json.loads((out / "receipt.json").read_text())
            dispatch, judgment, reply = [r for r in rows if r["event"] in ("dispatch", "judgment", "reply")]
            if (dispatch["request_id"] != receipt["request_id"] or judgment["step"] != summary["step"]
                    or any(r["action"] != receipt["action_id"] for r in (dispatch, judgment, reply))
                    or not summary["before"]["last_ns"] < dispatch["unix_ns"] <= judgment["unix_ns"]
                    < summary["capture_ns"] <= reply["unix_ns"] < summary["after"]["first_ns"]):
                raise ValueError("action and observation boundaries do not match")
        if gateway:
            stop = json.loads((out / "STOP").read_text())
            if (stop["cause"] != "rap_stop" or not (out / "rap_stop_seen").is_file()
                    or state["episode_id"] != "0" or stop["mono_ns"] <= rows[-1]["mono_ns"]
                    or stop["unix_ns"] <= summary.get("after", summary["before"])["last_ns"]):
                raise ValueError("unexpected stop boundary")
            summary.update(gateway_released=True, matched_stop=True, step_after_stop=state["physics_step"])
        return summary
    finally:
        if server:
            await server.stop(0)
        await runtime.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", choices=["B01", "C01"], default="B01")
    parser.add_argument("--reference", type=Path, help="Passed XR lift diagnostic for this case")
    parser.add_argument("--sim-write", action="store_true", help="Run one left-arm 10 mm lift")
    parser.add_argument("--gateway", action="store_true", help="Use an isolated XR gateway and verify handoff Stop")
    args = parser.parse_args()
    if args.sim_write != bool(args.reference):
        parser.error("real simulation requires both --sim-write and --reference")
    out = args.out.resolve()
    adapter = prepare_adapter(out, args.reference, case=args.case)
    if not args.sim_write:
        from rap.simulation_recording import CLOCK, Steps
        adapter.training_read = Steps().read
        adapter.environment_state_semantics = dict(recording_clock=CLOCK)
    result = asyncio.run(verify(adapter, out, args.sim_write, args.gateway))
    if not args.gateway and (json.loads((out / "STOP").read_text())["cause"] != "runtime_close"
                             or (out / "rap_stop_seen").exists() or (out / "rap-stop.jsonl").exists()):
        raise ValueError("unexpected inbound Stop on local close")
    result.update(case=args.case, diagnostic_only=True, worker="robotwin" if args.sim_write else "fixture")
    (out / "summary.json").write_text(json.dumps(result))
    print(json.dumps(result))


if __name__ == "__main__":
    main()

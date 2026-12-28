"""Read-only readiness check for a single local XR simulation."""
import json
import time


def check_platform(mcp, strict=False):
    result = mcp("tools/call", dict(name="rap", arguments=dict(op="status")))
    reply = result["result"]
    data = json.loads(reply["content"][0]["text"])
    if reply.get("isError") or data.get("ok") is not True:
        reason = ("connection refused" if "connection refused" in
                  str(data).lower() else "status unavailable")
        raise RuntimeError(reason)
    if strict:
        if data.get("runtime") != "wuji-lab-sim":
            raise RuntimeError("unexpected platform runtime")
        require_healthy(data["status"])


def require_healthy(state):
    if (state.get("healthy") is not True or state.get("busy") is not False
            or state.get("control_error") != ""):
        raise RuntimeError("runtime unavailable or busy")


def check_gateway(mcp):
    from shutdown_guard import slot_errors
    reply = mcp("tools/call", dict(name="rap", arguments=dict(op="action_status")))["result"]
    if reply.get("isError") or slot_errors(json.loads(reply["content"][0]["text"])):
        raise RuntimeError("gateway not idle or stop unconfirmed")


def check_brain_target(mcp):
    """Check the exact binding used by XR's Auto-Execute simulation route."""
    reply = mcp("tools/call", dict(name="rap", arguments=dict(op="brain_simulation_target")))["result"]
    data = json.loads(reply["content"][0]["text"])
    if (reply.get("isError") or data.get("ok") is not True
            or data.get("target") != {"machineId": "wuji-lab-sim", "address": "127.0.0.1:50055"}):
        raise RuntimeError("Brain direct simulation binding missing or changed")


def validate_machines(machines):
    enabled = [m for m in machines if m.get("enabled")]
    if [(m.get("id"), m.get("address")) for m in enabled] != [
            ("wuji-lab-sim", "127.0.0.1:50055")]:
        raise RuntimeError("expected only the local simulation")


def prelaunch(machines, mcp):
    """Read the platform slot without contacting or replacing its RAP endpoint."""
    from shutdown_guard import slot_errors
    validate_machines(machines())
    reply = mcp("tools/call", dict(name="rap", arguments=dict(op="action_status")))["result"]
    if reply.get("isError"):
        raise RuntimeError("gateway status unavailable")
    status = json.loads(reply["content"][0]["text"])
    problems = slot_errors(status)
    validate_machines(machines())
    return problems


def check_pair(local_status, mcp, *, strict=False):
    """Bracket the platform request with direct probes. Never dispatch actions."""
    for label, probe in (("local_before", local_status),
                         ("platform", lambda: check_platform(mcp, strict)),
                         ("local_after", local_status)):
        start = time.monotonic()
        try:
            probe()
            status = "ok"
        except Exception as exc:
            status = ("refused" if "connection refused" in str(exc).lower()
                      else "error")
        yield dict(source=label, status=status,
                   elapsed_ms=round((time.monotonic() - start) * 1000),
                   unix=time.time())


def wait_ready(local_status, mcp, validate, record, sleep=time.sleep, *, strict=False):
    """Only retry platform refusals bracketed by healthy live reads."""
    for delay in (0, 1, 2, 4, 8, 16, 30, 30, 30):
        sleep(delay)
        validate()
        rows = list(check_pair(local_status, mcp, strict=strict))
        record(rows)
        states = [row["status"] for row in rows]
        if states != ["ok", "refused", "ok"]:
            if states != ["ok"] * 3:
                return False
            if strict:
                validate()
                check_gateway(mcp)
                check_brain_target(mcp)
                validate()
            return True
    return False


if __name__ == "__main__":
    import sys

    import grpc
    from cerebellum_robot.rap_transport import RapTransport
    import xrapi

    endpoint = "127.0.0.1:50055"

    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true", help="Check runtime health and idle action slot")
    parser.add_argument("--gateway-only", action="store_true",
                        help="Read the previous slot before launching any simulator")
    args = parser.parse_args()
    if args.gateway_only and args.strict:
        parser.error("use --gateway-only before launch and --strict after listening")

    def validate():
        validate_machines(xrapi.machines())

    def direct():
        with grpc.insecure_channel(endpoint, options=(("grpc.use_local_subchannel_pool", 1),)) as channel:
            state = RapTransport(channel, address=endpoint).status(3)
            if args.strict:
                require_healthy(dict(healthy=state.healthy, busy=state.busy, control_error=state.control_error))

    def record(rows):
        print(json.dumps(rows), flush=True)

    try:
        if args.gateway_only:
            problems = prelaunch(xrapi.machines, xrapi.init.mcp)
            print(json.dumps(dict(idle=not problems, blockers=problems)), flush=True)
            passed = not problems
        else:
            passed = wait_ready(direct, xrapi.init.mcp, validate, record, strict=args.strict)
    except Exception as exc:
        sys.exit(f"Hold: platform or gateway preflight failed ({type(exc).__name__})")
    sys.exit(int(not passed))

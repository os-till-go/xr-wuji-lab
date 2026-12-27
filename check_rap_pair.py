"""Read-only readiness check for a single local XR simulation."""
import json
import time


def check_platform(mcp):
    result = mcp("tools/call", dict(name="rap", arguments=dict(op="status")))
    reply = result["result"]
    data = json.loads(reply["content"][0]["text"])
    if reply.get("isError") or data.get("ok") is not True:
        reason = ("connection refused" if "connection refused" in
                  str(data).lower() else "status unavailable")
        raise RuntimeError(reason)


def check_pair(local_status, mcp):
    """Bracket the platform request with direct probes. Never dispatch actions."""
    for label, probe in (("local_before", local_status),
                         ("platform", lambda: check_platform(mcp)),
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


def wait_ready(local_status, mcp, validate, record, sleep=time.sleep):
    """Only retry platform refusals bracketed by healthy live reads."""
    for delay in (0, 1, 2, 4, 8, 16, 30, 30, 30):
        sleep(delay)
        validate()
        rows = list(check_pair(local_status, mcp))
        record(rows)
        states = [row["status"] for row in rows]
        if states != ["ok", "refused", "ok"]:
            return states == ["ok"] * 3
    return False


if __name__ == "__main__":
    import sys

    import grpc
    from cerebellum_robot.rap_transport import RapTransport
    import xrapi

    endpoint = "127.0.0.1:50055"

    def validate():
        enabled = [m for m in xrapi.machines() if m.get("enabled")]
        if [(m.get("id"), m.get("address")) for m in enabled] != [
            ("wuji-lab-sim", endpoint)
        ]:
            sys.exit("Expected only the local simulation")

    def direct():
        with grpc.insecure_channel(endpoint) as channel:
            RapTransport(channel, address=endpoint).status(3)

    def record(rows):
        print(json.dumps(rows), flush=True)

    sys.exit(int(not wait_ready(direct, xrapi.init.mcp, validate, record)))

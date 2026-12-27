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


def check_pair(local_describe, mcp):
    """Bracket the platform request with direct probes. Never dispatch actions."""
    for label, probe in (("local_before", local_describe),
                         ("platform", lambda: check_platform(mcp)),
                         ("local_after", local_describe)):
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


if __name__ == "__main__":
    import asyncio
    import sys

    from rap.client import Client
    import xrapi

    enabled = [m for m in xrapi.machines() if m.get("enabled")]
    endpoint = "127.0.0.1:50055"
    if [(m.get("id"), m.get("address")) for m in enabled] != [
        ("wuji-lab-sim", endpoint)
    ]:
        sys.exit("Expected only the local simulation")

    async def direct():
        async with Client(endpoint) as client:
            await client.describe(timeout=5)

    rows = list(check_pair(lambda: asyncio.run(direct()), xrapi.init.mcp))
    print(json.dumps(rows))
    sys.exit(int(any(row["status"] != "ok" for row in rows)))

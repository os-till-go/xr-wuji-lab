"""Reproduce the teardown race with pinned XR Gateway and an in-memory connection.

Run with XR's platform interpreter. No sockets, platform service or RAP writes.
"""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

PLATFORM = Path(__file__).resolve().parent / "vendor/xr-harness/xr-cerebellum/cerebellum/platform"


def reproduce(early):
    from execution.gateway import Gateway
    address = "fixture"
    connection = Mock()
    gateway = Gateway(lambda: [address], connect=lambda _: connection)
    gateway.reserve(address, "test")
    connection.motion.Control.return_value = SimpleNamespace(WhichOneof=lambda _: "stopped")

    def idle(timeout):
        snap = gateway.snapshot(address)
        if not (snap["stopping"] and snap["reservation_revoked"] and snap["holder"] == "test"):
            raise AssertionError("release proof was not in flight")
        if early:
            raise ConnectionError("socket closed during idle check")

    connection.idle.side_effect = idle
    failures = gateway.revoke_owner("test")
    final = gateway.snapshot(address)
    connection.motion.Control.assert_called_once()
    connection.idle.assert_called_once()
    if early:
        if not (failures and final["blocked"] and final["reservation_revoked"]
                and final["reservation"] == final["holder"] == "test"):
            raise AssertionError("expected a retained reservation")
    elif failures or final["blocked"] or final["reservation_revoked"] or final["reservation"] or final["holder"]:
        raise AssertionError("expected a clean release")
    return "held" if early else "released"


if __name__ == "__main__":
    sys.path.insert(0, str(PLATFORM))
    for early in (True, False):
        print("disconnect_during_idle" if early else "finish_idle", reproduce(early))

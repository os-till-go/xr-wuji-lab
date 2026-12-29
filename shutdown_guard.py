"""Read-only evidence checks for the single-use XR simulation queue.

No network calls, retries, signals or marker updates. An idle snapshot is never
a substitute for a missing stop receipt. Call before recording reap.intent.
"""
import argparse
import json
import math
from pathlib import Path

from check_gateway import blockers

ADDRESS = "127.0.0.1:50055"


def _read(path):
    return json.loads(path.read_text(encoding="utf8"))


def slot_errors(slot):
    errors = blockers(slot)
    if not errors:
        gateway = slot["gateway"]
        if gateway.get("address") != ADDRESS:
            errors.append("gateway.address")
        if gateway.get("reservation_revoked") is not False:
            errors.append("gateway.reservation_revoked")
    return errors


def first_stop_allowed(folder, slot):
    """Only consider a first stop for an independently latched local cause."""
    cause = _read(folder / "STOP")["cause"]
    if cause not in {"operator", "episode_timeout", "orchestrator_hold", "late_reply",
                     "uncertain_reply", "cancelled"}:
        return False
    if (folder / "rap_stop_seen").exists() or not isinstance(slot, dict):
        return False
    gateway = slot.get("gateway")
    return (isinstance(gateway, dict) and slot.get("ok") is True
            and slot.get("ownership_known") is True and slot.get("blocked") is False
            and slot.get("stop_unconfirmed") is False and slot.get("outcome") in {"idle", "active", "reserved"}
            and gateway.get("address") == ADDRESS and gateway.get("available") is True
            and gateway.get("stopping") is False and gateway.get("blocked") == ""
            and gateway.get("reservation_revoked") is False
            and gateway.get("stop_unconfirmed") is False)


def terminal_stop(receipt):
    if not isinstance(receipt, dict):
        return False
    gateway = receipt.get("gateway")
    safe = receipt.get("safe_stop")
    return (receipt.get("ok") is True and receipt.get("terminal") is True
            and receipt.get("outcome") == "terminal" and receipt.get("pending") is False
            and receipt.get("dispatched") is True and receipt.get("blocked") is False
            and receipt.get("stop_unconfirmed") is False
            and isinstance(receipt.get("request_id"), str) and bool(receipt["request_id"])
            and type(receipt.get("stop_epoch")) is int and receipt["stop_epoch"] >= 0
            and isinstance(safe, dict) and safe.get("ok") is True and safe.get("pending") is False
            and isinstance(gateway, dict) and gateway.get("address") == ADDRESS
            and gateway.get("available") is True and gateway.get("stop_unconfirmed") is False
            and gateway.get("blocked") == "" and gateway.get("stopping") is False)


def motion_errors(folder, stop):
    pending = None
    seen = set()
    ready = False
    previous_ns = 0
    with (folder / "motion.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            if not line.endswith("\n"):
                return ["partial_motion"]
            row = json.loads(line)
            event = row["event"]
            stamp = row.get("mono_ns")
            if type(stamp) is not int or stamp < previous_ns:
                return ["invalid_motion_clock"]
            previous_ns = stamp
            # A paired reply alone cannot place the final worker events before STOP.
            if stamp >= stop["mono_ns"] and event not in {"dispatch", "locked", "interrupted"}:
                return ["motion_at_or_after_stop"]
            if event == "ready" and not ready:
                ready = True
            elif not ready or event in {"ready", "locked", "interrupted"}:
                return ["uncertain_motion"]
            elif event == "dispatch":
                action = row["action"]
                if not action or pending is not None or action in seen or stamp >= stop["mono_ns"]:
                    return ["invalid_dispatch"]
                pending = action
                seen.add(action)
            elif event == "reply":
                if pending is None or row["action"] != pending:
                    return ["unmatched_reply"]
                pending = None
            elif event not in {"worker_start", "plan", "progress", "feedback", "judgment", "rejected"} or (
                    pending is None or row["action"] != pending):
                return ["unexpected_motion"]
    return [] if ready and pending is None else ["missing_ready_or_reply"]


def confirmed_handoff(job, folder, stop, epoch, client_log):
    """Match a single inbound Stop to an independent platform receive log."""
    if (stop["cause"] != "rap_stop" or not (folder / "rap_stop_seen").is_file()
            or any((job / name).exists() for name in ("stop.intent", "stop.receipt", "stop.error.json"))
            or not (job / "cancel.intent").is_file()):
        return False
    before = _read(job / "before-stop.json")
    suppressed = _read(job / "stop.suppressed.json")
    if (slot_errors(before) or type(before.get("stop_epoch")) is not int or before["stop_epoch"] != epoch
            or type(suppressed.get("at")) not in (int, float) or not math.isfinite(suppressed["at"])
            or suppressed.get("reason") != "prior or uncertain stop"):
        return False
    server_log = folder / "rap-stop.jsonl"
    if server_log.samefile(client_log):
        return False
    # Parse one JSON object per side. Duplicates or concatenated calls fail closed.
    server, client = _read(server_log), _read(client_log)
    for key in ("request_id", "operation_id"):
        if not isinstance(server.get(key), str) or not server[key].strip() or client.get(key) != server[key]:
            return False
    return (server.get("ownership_handoff") is True and client.get("handoff") is True
            and client.get("request_match") is True and client.get("event") == "completed"
            and server.get("outcome") in ("result", "stopped") and server["outcome"] == client.get("outcome")
            and all(row.get("status") == "succeeded" and row.get("stopped") is True
                    and type(row.get("mono_ns")) is int and row["mono_ns"] >= stop["mono_ns"]
                    for row in (server, client))
            and type(server["unix_ns"]) is int and type(stop["unix_ns"]) is int
            and stop["unix_ns"] <= server["unix_ns"] <= suppressed["at"] * 1e9)


def audit(job, folder, *, handoff_client=None):
    """Inspect one submitted job. Also require fresh live checks at teardown."""
    errors = []
    try:
        stop = _read(folder / "STOP")
        if Path(_read(job / "out.json")).resolve() != folder.resolve():
            errors.append("wrong_run")
        if stop["cause"] in {"uncertain_reply", "unknown_ack", "late_reply", "cancelled"}:
            errors.append("uncertain_receipt")
        if stop["cause"] not in {"turn_end", "episode_timeout", "operator", "rap_stop",
                                 "orchestrator_hold"} or type(stop["mono_ns"]) is not int:
            errors.append("invalid_stop")
        if _read(job / "accepted.json").get("accepted") is not True:
            errors.append("acceptance_unknown")
        events = [json.loads(line)["event"] for line in
                  (job / "events.jsonl").read_text(encoding="utf8").splitlines()]
        if ([e["seq"] for e in events] != list(range(len(events)))
                or sum(e["type"] == "turn/end" for e in events) != 1):
            errors.append("session_incomplete")
        permissions = [r["event"]["data"]["preset"] for r in _read(job / "closed.json")
                       if r["event"]["type"] == "permission/preset"]
        if not permissions or permissions[-1] != "workspace-write":
            errors.append("permission_not_restored")
        sent = (job / "stop.intent").exists()
        received = (job / "stop.receipt").exists()
        before = _read(job / "gateway-pre-send.json")
        epoch = before.get("stop_epoch")
        if slot_errors(before) or type(epoch) is not int or epoch < 0:
            errors.append("invalid_initial_slot")
            epoch = -1
        if handoff_client is not None:
            if not confirmed_handoff(job, folder, stop, epoch, handoff_client):
                errors.append("handoff_unconfirmed")
        elif (sent or received or (job / "cancel.intent").exists()
                or (folder / "rap_stop_seen").exists() or stop["cause"] != "turn_end"):
            receipt = _read(job / "stop.receipt") if sent and received else None
            if not terminal_stop(receipt):
                errors.append("stop_unconfirmed")
            else:
                epoch += 1
                if receipt["stop_epoch"] != epoch:
                    errors.append("wrong_stop_epoch")
        if (job / "stop.error.json").exists() or (
                handoff_client is None and (job / "stop.suppressed.json").exists()):
            errors.append("stop_uncertain")
        if (job / "cancel.intent").exists() and _read(job / "cancel.receipt").get("accepted") is not True:
            errors.append("cancel_unconfirmed")
        errors.extend(motion_errors(folder, stop))
        after = _read(job / "after.json") if (job / "after.json").exists() else {}
        if slot_errors(after):
            errors.append("gateway_release_missing")
        elif type(after.get("stop_epoch")) is not int or after["stop_epoch"] != epoch:
            errors.append("gateway_epoch_changed")
    except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError):
        errors.append("incomplete_evidence")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--rap-port", type=int, default=50055,
                        help="expected loopback simulator port for this evidence set")
    parser.add_argument("--handoff-client", type=Path, help="Single independent inbound Stop terminal log")
    args = parser.parse_args()
    if not 1 <= args.rap_port <= 65535:
        parser.error("invalid RAP port")
    ADDRESS = f"127.0.0.1:{args.rap_port}"
    failures = audit(args.job, args.folder, handoff_client=args.handoff_client)
    print(json.dumps(dict(evidence_errors=failures, read_only=True)))
    raise SystemExit(int(bool(failures)))

"""Read a fresh XR RAP action_status JSON from stdin. Never issue a command."""
import json
import sys


def blockers(status):
    if not isinstance(status, dict) or not isinstance(status.get("gateway"), dict):
        return ["invalid status"]
    expected = {
        "ok": True, "busy": False, "accepting_actions": True,
        "ownership_known": True, "paused": False, "human_hold": False,
        "blocked": False, "stop_unconfirmed": False, "outcome": "idle",
        "active_task_id": None, "active_request_id": None, "active_action_id": None,
    }
    gateway = {
        "available": True, "owner": None, "request_id": None,
        "reservation": None, "holder": None, "stopping": False,
        "blocked": "", "stop_unconfirmed": False,
    }
    problems = []
    for prefix, row, fields in [("", status, expected), ("gateway.", status["gateway"], gateway)]:
        for key, value in fields.items():
            if key not in row or type(row[key]) is not type(value) or row[key] != value:
                problems.append(prefix + key)
    return problems


if __name__ == "__main__":
    try:
        errors = blockers(json.load(sys.stdin))
    except (ValueError, UnicodeError):
        sys.exit("Invalid status JSON")
    if errors:
        sys.exit("Hold: " + ", ".join(errors))
    print("Idle gateway snapshot")

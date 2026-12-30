"""Turn-based decision interface to a private, read-only XR Brain session."""
import base64
import hashlib
import http.cookiejar
from io import BytesIO
import json
from pathlib import Path
import sys
import time
import urllib.request
import uuid

from PIL import Image

import cases
from experiments.phase2.pi05_policy import CAMERAS, observation
from experiments.phase2.robotwin_probe import write_json


def decision(text, index):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate decision field")
        return dict(pairs)

    value = json.loads(text, object_pairs_hook=unique)
    if (not isinstance(value, dict) or set(value) != {"frame", "op", "instruction"}
            or type(value["frame"]) is not int or value["frame"] != index
            or value["op"] not in ("execute", "stop") or not isinstance(value["instruction"], str)):
        raise ValueError("invalid or stale decision")
    task = value["instruction"]
    if task != task.strip() or (value["op"] == "execute") != bool(task):
        raise ValueError("missing instruction or ambiguous stop")
    return value


def content(spec, folder, index, previous, final=False):
    frame = folder / f"frame-{index}.npz"
    record = json.loads(frame.with_suffix(".json").read_text())
    state = record["env"]
    if (record["case"] != spec["case"] or state["task"] != spec["task"]
            or state["seed"] != spec["seed"] or state["instruction"] != spec["instruction"]):
        raise ValueError("frame differs from task")
    # Exclude privileged simulator poses, evaluation internals and file paths.
    feedback = dict(frame=index, rows=state["steps"], physics_steps=state["physics_step"],
                    measured=record["measured"], previous=previous, success=state["success"])
    text = (
        "You are the high-level planner in an isolated RoboTwin simulation. No tools. "
        "The simulator is controlled only by a separate language-conditioned policy. "
        "Review the three current RGB images (front, left wrist, right wrist) and measured feedback. "
        "Select the next English subgoal for one 32-row action chunk. You may repeat an instruction to "
        "continue or change it based on visible progress. Preserve the task constraints. "
        "Do not infer a grasp from a closed gripper. Return only a JSON object with exactly "
        f'{{"frame":{index},"op":"execute","instruction":"your English instruction"}} '
        f'or {{"frame":{index},"op":"stop","instruction":""}} to end the episode. '
        + ("This is the terminal observation. Acknowledge it using stop only. " if final else "")
        + "\nOriginal task: " + spec["instruction"] + "\nFeedback: " + json.dumps(feedback, allow_nan=False)
    )
    items = [dict(type="text", text=text)]
    for camera, rgb in observation(frame, spec["instruction"])["images"].items():
        buf = BytesIO()
        Image.fromarray(rgb.transpose(1, 2, 0)).save(buf, format="PNG")
        items.append(dict(type="image", mediaType="image/png", name=CAMERAS[camera] + ".png",
                          data=base64.b64encode(buf.getvalue()).decode()))
    return items


def verify_feedback(events, items, objects):
    messages = [e["data"]["content"] for e in events if e["type"] == "user/message"
                and any(i["type"] == "image" for i in e["data"]["content"])]
    message, = messages
    original = [i for i in message if i["type"] == "text"]
    if items[0] not in original:
        raise ValueError("unmatched feedback text")
    attachments = [i["attachment"] for i in message if i["type"] == "image"]
    for item, att in zip(items[1:], attachments, strict=True):
        png = base64.b64decode(item["data"], validate=True)
        digest = hashlib.sha256(png).hexdigest()
        if (att["name"] != item["name"] or att["attachmentId"] != "sha256:" + digest
                or att["mediaType"] != "image/png" or (objects / digest[:2] / digest).read_bytes() != png):
            raise ValueError("unmatched Brain attachment")


def verify_turn(events, items, model, objects):
    def data(kind):
        return [e["data"] for e in events if e["type"] == kind]

    start, = data("turn/start")
    end, = data("turn/end")
    if (end["turn"] != start["turn"] or end["reason"]["kind"] != "completed"
            or data("tool/call") or data("permission/preset")):
        raise ValueError("expected one completed decision without tools or permission changes")
    # request/context only appears when the context changes. Every answer
    # carries its own model identity, including later turns of the same session.
    answer, = data("assistant/message")
    source = answer["message"]["source"]
    if (source["kind"] != "model" or source["model"] != model
            or any(c["model"] != model for c in data("request/context"))):
        raise ValueError("unexpected Brain model")
    verify_feedback(events, items, objects)
    if answer["turn"] != start["turn"]:
        raise ValueError("unmatched reply")
    text, = [i["text"] for i in answer["message"]["content"] if i["type"] == "text"]
    return text


class Brain:
    def __init__(self, site, folder, *, preset="xr-brain"):
        if preset not in ("xr-brain", "lab-decision"):
            raise ValueError("unknown decision preset")
        sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/deploy"))
        import stack

        self.stack = stack
        self.config = c = stack.validate(stack.read(site), role="core")
        if (any(c[name]["host"] != "127.0.0.1" or c[name]["port"] == 50055 for name in ("harness", "platform"))
                or c["rap"].get("address")):
            raise ValueError("requires a private loopback core with no RAP")
        self.model = c["harness"]["model"]["id"]
        self.objects = stack.state_root(c) / "harness/attachments/v1/objects"
        self.folder = folder
        self.idle()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.url = "http://127.0.0.1:" + str(c["harness"]["port"])
        token = stack.harness_launch_token(c)
        if not token:
            raise RuntimeError("no private Brain launch")
        with self.opener.open(self.url + "/?token=" + token, timeout=10) as response:
            response.read()
        self.sid = self.api("session/create", request=dict(agentPreset=preset))["sessionId"]
        write_json(folder / "session.json", dict(session=self.sid, model=self.model, preset=preset))
        self.api("commands/execute", agentId=self.sid, line="/permission read-only", submittedAttachments=[])
        for _ in range(20):
            presets = [e["data"]["preset"] for e in self.events() if e["type"] == "permission/preset"]
            if presets and presets[-1] == "read-only":
                return
            time.sleep(0.5)
        raise RuntimeError("read-only session not confirmed")

    def idle(self):
        if self.stack.platform_request(self.config, "/cerebellum/system0/machines")["machines"] != []:
            raise RuntimeError("unexpected devices on decision core")

    def api(self, method, **args):
        body = dict(type="client-request", rpcId=str(uuid.uuid4()), method=method, payload=dict(args=args))
        req = urllib.request.Request(self.url + "/api/" + method, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with self.opener.open(req, timeout=25) as res:
            response = json.load(res)
        if "result" not in response:
            raise RuntimeError("Brain rejected " + method)
        return response["result"].get("value", response["result"])

    def events(self):
        result = self.api("session/page", request=dict(address=dict(kind="session", sessionId=self.sid)))
        return [row["event"] for row in result["records"]]

    def decide(self, spec, index, previous, stopped, final=False):
        self.idle()
        items = content(spec, self.folder, index, previous, final)
        seq = max(e["seq"] for e in self.events())
        req = dict(requestId=str(uuid.uuid4()), sessionId=self.sid, mode="queue", content=items)
        write_json(self.folder / f"input-{index}.json", req)
        if stopped():
            raise InterruptedError("stopped before decision")
        finished = False
        try:
            received = self.api("session/prompt", request=req)
            write_json(self.folder / f"accepted-{index}.json", received)
            if received.get("accepted") is not True:
                raise RuntimeError("unknown prompt acceptance")
            while not stopped():
                events = [e for e in self.events() if e["seq"] > seq]
                finished = any(e["type"] == "turn/end" for e in events)
                if finished or any(e["type"] == "tool/call" for e in events):
                    write_json(self.folder / f"events-{index}.json", events)
                    result = decision(verify_turn(events, items, self.model, self.objects), index)
                    write_json(self.folder / f"decision-{index}.json", result)
                    if final and result["op"] != "stop":
                        raise ValueError("terminal acknowledgement missing")
                    self.idle()
                    return result
                time.sleep(0.5)
            raise InterruptedError("decision stopped")
        finally:
            if not finished:
                self.api("session/cancel", request=dict(sessionId=self.sid))

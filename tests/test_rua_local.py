"""Exercise the loopback provider with synthetic images and no checkpoint."""
import base64
from http.client import HTTPConnection
from http.server import HTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch

from PIL import Image

from experiments.phase2 import context_policy, rua_context, rua_local
from experiments.phase2.audit_probes import check_preset, check_request


def picture(value):
    buf = BytesIO()
    Image.new("RGB", (320, 240), (value, 0, 0)).save(buf, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return dict(type="image_url", image_url=dict(url=url))


class Loopback(unittest.TestCase):
    def test_tool_free_preset_must_match_both_sessions_and_raw_request(self):
        patch_rows = rua_local.read(Path(rua_local.__file__).with_name("decision-preset.json"))
        self.assertEqual(patch_rows[0], dict(id="tool-working-directory", disabled=True))
        row, = patch_rows[1]["insert"]
        persona, = row["config"]["plugins"]
        self.assertTrue(persona["config"]["complete"])
        self.assertFalse(persona["config"]["includeRuntimeContext"])
        meta = dict(preset=row["config"]["id"])
        req = dict(messages=[dict(role="system", content=persona["config"]["prefix"])])
        self.assertEqual(check_preset(meta, meta, req), "lab-decision")
        for other, request in [({}, req), (meta, dict(req, tools=["skill"])),
                               (meta, dict(messages=[dict(role="system", content="other")]))]:
            with self.assertRaises(ValueError):
                check_preset(meta, other, request)
        self.assertEqual(check_preset({}, {}, {}), "xr-brain")

    def test_offline_json_block_is_not_a_live_decision(self):
        probe = dict(frame=8, final=False)
        value = dict(frame=8, op="execute", instruction="Inspect the can.")
        block = "```json\n" + json.dumps(value) + "\n```"
        reply = dict(text=block, finish="stop")
        self.assertEqual(rua_context.classify(reply, probe), "invalid")
        self.assertEqual(context_policy.inspect_reply(reply, probe), ("json_block", value))
        for text in [block + "extra", block + "\n" + block, "<tool_call>" + block,
                     block.replace("8", "7"), block.replace("```json", "```python")]:
            self.assertIsNone(context_policy.inspect_reply(dict(reply, text=text), probe)[1])
        self.assertIsNone(context_policy.inspect_reply(dict(reply, finish="length"), probe)[1])
        self.assertIsNone(context_policy.inspect_reply(reply, dict(probe, final=True))[1])

    def test_context_controls_change_only_declared_fields(self):
        prompt = dict(type="text", text="Inspect")
        views = [picture(i) for i in (1, 2, 3)]
        original = [prompt] + [dict(type="image", data=p["image_url"]["url"].split(",")[1]) for p in views]
        request = dict(model=rua_local.MODEL, stream=True, tools=["stub"], messages=[
            dict(role="system", content="test"), dict(role="user", content=[
                prompt, dict(type="text", text="caption"), *views])])
        reduced = rua_context.variant(request, original, "no_tools")
        self.assertNotIn("tools", reduced)
        self.assertEqual(reduced["messages"], request["messages"])
        task = rua_context.variant(request, original, "task")
        self.assertNotIn("tools", task)
        self.assertEqual(task["messages"], [dict(role="user", content=[prompt, *views])])
        self.assertEqual(request["tools"], ["stub"])
        self.assertEqual(len(request["messages"]), 2)
        with self.assertRaises(ValueError):
            rua_context.variant(request, [prompt, *reversed(original[1:])], "task")

    def test_control_never_repairs_model_output(self):
        probe = dict(frame=0, final=True)
        reply = dict(text='{"op":"stop","frame":0,"instruction":""}', finish="stop")
        self.assertEqual(rua_context.classify(reply, probe), "stop")
        self.assertEqual(rua_context.classify(dict(reply, finish="length"), probe), "truncated")
        self.assertEqual(rua_context.classify(dict(reply, text="<tool_call>skill</tool_call>"), probe), "invalid")
        self.assertEqual(rua_context.classify(dict(reply, text=json.dumps(
            dict(frame=0, op="execute", instruction="lift"))), probe), "invalid_terminal")

    def test_visible_cards_and_cpu_offload(self):
        for count, offloaded in [(1, 50), (2, 26), (3, 0)]:
            layout = rua_local.gpu_layout(count)
            self.assertEqual(layout["model.visual"], layout["model.language_model.embed_tokens"])
            self.assertEqual(layout["model.language_model.norm"], layout["lm_head"])
            self.assertEqual(layout["lm_head"], count - 1)
            layers = [layout[f"model.language_model.layers.{i}"] for i in range(64)]
            self.assertEqual(layers.count("cpu"), offloaded)
            self.assertEqual(set(layers) - {"cpu"}, set(range(count)))
        with self.assertRaises(ValueError):
            rua_local.gpu_layout(4)

    def test_provider_must_receive_exact_task_and_ordered_images(self):
        prompt = dict(type="text", text="Inspect")
        views = [picture(i) for i in (1, 2, 3)]
        original = [prompt] + [dict(type="image", data=p["image_url"]["url"].split(",")[1]) for p in views]
        message = dict(role="user", content=[prompt, *views])
        request = dict(model=rua_local.MODEL, stream=True, messages=[message])
        check_request(request, original)
        for bad in [[prompt, *reversed(views)], [dict(prompt, text="new task"), *views]]:
            message["content"] = bad
            with self.assertRaises(ValueError):
                check_request(request, original)

    def test_three_inline_views_only(self):
        views = [picture(i) for i in (1, 2, 3)]
        prompt = dict(type="text", text="Inspect")
        normalized, images = rua_local.decode_messages([dict(role="user", content=[prompt, *views])])
        self.assertEqual(normalized[0]["content"], [prompt] + [dict(type="image")] * 3)
        self.assertEqual([i.getpixel((0, 0))[0] for i in images], [1, 2, 3])
        for bad in [views[:2], views * 2, [dict(type="image_url", image_url=dict(url="https://example.org"))]]:
            with self.assertRaises(ValueError):
                rua_local.decode_messages([dict(role="user", content=bad)])

    def test_title_does_not_consume_a_decision_or_reuse_a_stream(self):
        with TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), rua_local.Handler) as server:
            server.count = 0
            server.authorization = "Bearer local-test"
            server.out = Path(tmp)
            server.model = server.processor = None
            server.timeout = 2

            def submit(role, content, *, heartbeat=False):
                thread = Thread(target=server.handle_request)
                thread.start()
                client = HTTPConnection(*server.server_address, timeout=3)
                try:
                    request = dict(model=rua_local.MODEL, messages=[dict(role=role, content=content)], stream=True)
                    client.request("POST", "/v1/chat/completions", body=json.dumps(request),
                                   headers={"Authorization": server.authorization})
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    text = response.read().decode()
                    self.assertTrue(text.endswith("data: [DONE]\n\n"))
                    self.assertEqual(text.startswith(": prefill\n\n"), heartbeat)
                    first = next(line for line in text.splitlines() if line.startswith("data: "))
                    return json.loads(first.removeprefix("data: "))
                finally:
                    client.close()
                    thread.join(timeout=3)

            def slow_reply(*args):
                time.sleep(0.1)
                return dict(text="test answer", finish="stop")

            with patch.object(rua_local, "generate", side_effect=slow_reply) as model, \
                    patch.object(rua_local, "HEARTBEAT_S", 0.01):
                title = submit("system", "Create a concise title for a session")
                self.assertEqual(server.count, 0)
                model.assert_not_called()
                reply = submit("user", [picture(i) for i in range(3)], heartbeat=True)
                self.assertNotEqual(title["id"], reply["id"])
                self.assertEqual(reply["choices"][0]["delta"]["content"], "test answer")
                model.assert_called_once()
                self.assertEqual(server.count, 1)
                self.assertEqual(rua_local.read(server.out / "reply-0.json")["text"], "test answer")

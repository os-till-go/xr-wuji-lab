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

from experiments.phase2 import rua_local
from experiments.phase2.audit_probes import check_request


def picture(value):
    buf = BytesIO()
    Image.new("RGB", (320, 240), (value, 0, 0)).save(buf, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return dict(type="image_url", image_url=dict(url=url))


class Loopback(unittest.TestCase):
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

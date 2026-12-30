"""Serve one-shot XR decision probes on loopback with the pinned RUA-R1 BF16 model."""
import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from pathlib import Path
import secrets
from threading import Event, Thread
import time
from urllib.parse import urlparse

from PIL import Image

from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json

MODEL = "RLinf/RUA-R1"
REVISION = "8451de50624d8e4dfa6b16a73379be9ee3a25fb3"
MANIFEST = "a70474d620a30229983b3508a977acd51973e678a619c23a1383aa6bc9a5c3af"
HEARTBEAT_S = 15


def gpu_layout(count):
    """Keep room for the full XR prompt and one streamed layer on the input card."""
    if count not in (1, 2, 3):
        raise ValueError("expected one to three visible GPUs")
    last = count - 1
    mapping = {"model.visual": 0, "model.language_model.embed_tokens": 0,
               "model.language_model.rotary_emb": 0, "model.language_model.norm": last, "lm_head": last}
    # Accelerate stages CPU weights on card 0 for each forward pass.
    layers = {1: [0] * 14 + ["cpu"] * 50,
              2: [0] * 17 + ["cpu"] * 26 + [1] * 21,
              3: [0] * 19 + [1] * 24 + [2] * 21}
    for index, device in enumerate(layers[count]):
        mapping[f"model.language_model.layers.{index}"] = device
    return mapping


def verify_checkpoint(root, metadata):
    files = {f["rfilename"]: [f["size"], f.get("lfs", {}).get("sha256", f["blobId"])]
             for f in metadata["siblings"] if f["rfilename"].endswith((".safetensors", ".json", ".jinja"))}
    checksum = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    if metadata["sha"] != REVISION or metadata["id"] != MODEL or checksum != MANIFEST:
        raise ValueError("unexpected checkpoint manifest")
    for name, (size, expected) in files.items():
        path = root / name
        if path.stat().st_size != size:
            raise ValueError(f"unexpected file size for {name}")
        # Hugging Face reports SHA-256 for LFS files and Git blob IDs otherwise.
        h = hashlib.sha256() if len(expected) == 64 else hashlib.sha1(f"blob {size}\0".encode())
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(8 << 20), b""):
                h.update(block)
        if h.hexdigest() != expected:
            raise ValueError(f"checkpoint mismatch for {name}")


def decode_messages(messages):
    images = []
    normalized = []
    for message in messages:
        content = message["content"]
        if message["role"] not in ("system", "user"):
            raise ValueError("expected a fresh single-turn session")
        if isinstance(content, str):
            normalized.append(message)
            continue
        parts = []
        for item in content:
            if item["type"] == "text":
                parts.append(item)
                continue
            if item["type"] != "image_url":
                raise ValueError("unsupported message part")
            header, _, encoded = item["image_url"]["url"].partition(",")
            if header != "data:image/png;base64" or len(images) >= 3:
                raise ValueError("expected three inline PNGs")
            with Image.open(BytesIO(base64.b64decode(encoded, validate=True))) as image:
                if image.format != "PNG" or image.size != (320, 240):
                    raise ValueError("unexpected camera image")
                images.append(image.convert("RGB"))
            parts.append({"type": "image"})
        normalized.append(dict(message, content=parts))
    if len(images) != 3:
        raise ValueError("missing camera views")
    return normalized, images


def generate(model, processor, request):
    import torch

    messages, images = decode_messages(request["messages"])
    text = processor.apply_chat_template(messages, tools=request.get("tools"), tokenize=False,
                                         add_generation_prompt=True, enable_thinking=False)
    inputs = processor(text=text, images=images, return_tensors="pt").to(model.get_input_embeddings().weight.device)
    length = inputs.input_ids.shape[1]
    if length > 24576 or inputs.image_grid_thw.tolist() != [[1, 16, 20]] * 3:
        raise ValueError("unexpected probe context or image grid")
    torch.manual_seed(42)
    cards = sorted({p.device.index for p in model.parameters() if p.is_cuda})
    for device in cards:
        torch.cuda.synchronize(device)
        torch.cuda.reset_peak_memory_stats(device)
    start = time.monotonic()
    with torch.inference_mode():
        output = model.generate(**inputs, max_new_tokens=min(192, request["max_completion_tokens"]),
                                do_sample=True, temperature=0.6, top_p=0.9, top_k=20)
    tokens = output[0, length:]
    eos = model.generation_config.eos_token_id
    stopped = tokens[-1].item() in (eos if isinstance(eos, list) else [eos])
    answer = processor.decode(tokens, skip_special_tokens=True, clean_up_tokenization_spaces=False)
    return dict(text=answer, finish="stop" if stopped else "length", elapsed_s=time.monotonic() - start,
                peak_allocated_mib=[torch.cuda.max_memory_allocated(i) >> 20 for i in cards],
                prompt_tokens=length, completion_tokens=len(tokens))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions" or not secrets.compare_digest(
                self.headers.get("Authorization", ""), self.server.authorization):
            self.send_error(403)
            return
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 4 << 20:
            self.send_error(413)
            return
        request = json.loads(self.rfile.read(length))
        if request.get("model") != MODEL or request.get("stream") is not True:
            self.send_error(400)
            return
        first = request["messages"][0]
        if (first["role"] == "system" and isinstance(first["content"], str)
                and first["content"].startswith("Create a concise title")):
            # XR requests a sidebar title separately. It never goes to the policy.
            self.start_stream()
            self.finish_stream("RUA-R1 diagnostic", "stop")
            return
        server = self.server
        index = server.count
        server.count += 1
        write_json(server.out / f"request-{index}.json", request)
        self.start_stream()
        # CPU prefill may outlast the HTTP client's idle timeout. SSE comments
        # carry no answer tokens and do not extend the XR decision deadline.
        done = Event()
        pulse = Thread(target=self.keep_alive, args=(done,))
        pulse.start()
        try:
            result = generate(server.model, server.processor, request)
            write_json(server.out / f"reply-{index}.json", result)
            if result["finish"] != "stop":
                raise ValueError("truncated generation")
        except Exception:
            server.failed = True
            raise
        finally:
            done.set()
            pulse.join()
        self.finish_stream(result["text"], result["finish"])

    def keep_alive(self, done):
        while not done.wait(HEARTBEAT_S):
            try:
                self.wfile.write(b": prefill\n\n")
            except OSError:
                return

    def start_stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

    def finish_stream(self, text, reason):
        request_id = "chatcmpl-" + secrets.token_hex(12)
        for delta, finish in [({"role": "assistant", "content": text}, None), ({}, reason)]:
            chunk = dict(id=request_id, object="chat.completion.chunk",
                         created=int(time.time()), model=MODEL,
                         choices=[dict(index=0, delta=delta, finish_reason=finish)])
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def load_model(checkpoint, gpus):
    import torch
    from transformers import AutoProcessor, Qwen3_5ForConditionalGeneration

    if gpus:
        if torch.cuda.device_count() != gpus or any(
                torch.cuda.mem_get_info(i)[0] < (23000 << 20) for i in range(gpus)):
            raise RuntimeError("check visible GPU count and at least 23000 MiB free on each")
        from fla.ops.gated_delta_rule import chunk_gated_delta_rule

        if not callable(chunk_gated_delta_rule):
            raise RuntimeError("missing Flash Linear Attention kernel")

    processor = AutoProcessor.from_pretrained(checkpoint, local_files_only=True)
    model, info = Qwen3_5ForConditionalGeneration.from_pretrained(
        checkpoint, dtype=torch.bfloat16, local_files_only=True, attn_implementation="sdpa",
        device_map=gpu_layout(gpus) if gpus else None, output_loading_info=True)
    if any(info.values()):
        raise RuntimeError("checkpoint did not load cleanly")
    model.eval()
    return model, processor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--site", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--count", type=int, default=1, choices=range(1, 5))
    parser.add_argument("--gpus", type=int, choices=(1, 2, 3), help="use this many visible idle 24 GiB GPUs")
    args = parser.parse_args()
    verify_checkpoint(args.checkpoint, read(args.manifest))
    print("Verified RUA-R1", REVISION, flush=True)
    if not args.site:
        return
    if not args.out:
        parser.error("--site requires --out")
    site = read(args.site)
    model = site["harness"]["model"]
    url = urlparse(model["baseURL"])
    if (model["id"] != MODEL or url.scheme != "http" or url.hostname != "127.0.0.1"
            or not url.port or url.port == 50055 or url.path != "/v1" or site["rap"]["address"]):
        raise ValueError("expected a dedicated local RUA-R1 site without RAP")
    key = read(args.site.parent / "secrets.json")["XR_API_KEY"]
    if not key:
        raise ValueError("missing local site credential")
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)

    with HTTPServer(("127.0.0.1", url.port), Handler) as server:
        server.out = args.out
        server.authorization = "Bearer " + key
        server.count = 0
        server.failed = False
        server.timeout = 1
        server.model, server.processor = load_model(args.checkpoint, args.gpus)
        print("Ready for XR decision probes", flush=True)
        deadline = time.monotonic() + 1200 * args.count
        while server.count < args.count and time.monotonic() < deadline and not (args.out / "STOP").exists():
            server.handle_request()
            if server.failed:
                raise RuntimeError("aborted on inference error")
        if server.count != args.count:
            raise InterruptedError("incomplete decision probes")


if __name__ == "__main__":
    main()

"""Inference-only OpenPI policy for the pinned RoboTwin checkpoint."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

from experiments.phase2.robotwin_probe import digest, write_json

WEIGHTS = "de8e03a445f3e0af417a9d61a903d342fca5b6a5b4fdc6f20445e14ad25692eb"
NORM = "1dce5ceb9a98eaa6ae587795e0e8977dc3ce046a7ba0a5ec07858ea896ed1adb"
TOKENIZER = "8986bb4f423f07f8c7f70d0dbe3526fb2316056c17bae71b1ea975e77a168fc6"
CAMERAS = {"cam_high": "head", "cam_left_wrist": "left_wrist", "cam_right_wrist": "right_wrist"}
SUBGOALS = {
    "B01": ("Pick up the red block.", "Pick up the blue block."),
    "C01": ("Pick up the beverage can with printed label.", "Pick up the Coca-Cola can."),
}


def verify_file(path, expected):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 << 20), b""):
            h.update(block)
    if h.hexdigest() != expected:
        raise ValueError(f"checkpoint digest mismatch for {path.name}")


def observation(frame, prompt):
    record = json.loads(frame.with_suffix(".json").read_text())
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("empty prompt")
    with np.load(frame, allow_pickle=False) as arrays:
        state = arrays["state"]
        images = {name: arrays[name] for name in CAMERAS}
    if (state.shape != (14,) or not np.isfinite(state).all() or not np.array_equal(state, record["native"])
            or np.any((state[[6, 13]] < 0) | (state[[6, 13]] > 1))):
        raise ValueError("native state mismatch")
    for name, role in CAMERAS.items():
        image = images[name]
        if (image.dtype != np.uint8 or image.shape != (3, 240, 320)
                or digest(image.transpose(1, 2, 0)) != record["rgb"][role]):
            raise ValueError(f"unexpected camera input {name}")
    return dict(state=state, images=images, prompt=prompt)


def observation_id(frame, data):
    """Bind the actual model inputs to this episode's private observation path."""
    identity = [str(frame.resolve()), digest(data["state"]),
                *[digest(data["images"][name]) for name in CAMERAS]]
    return hashlib.sha256(json.dumps(identity).encode("utf8")).hexdigest()


def config_and_stats(folder):
    from openpi.models.pi0_config import Pi0Config
    from openpi.shared import normalize
    from openpi.training.config import LeRobotAlohaDataConfig, TrainConfig

    verify_file(folder / "norm_stats.json", NORM)
    verify_file(Path(os.environ["OPENPI_DATA_HOME"]) / "big_vision/paligemma_tokenizer.model", TOKENIZER)
    config = TrainConfig(
        name="pi05_robotwin2_diagnostic",
        model=Pi0Config(pi05=True, action_horizon=32, pytorch_compile_mode=None),
        data=LeRobotAlohaDataConfig(repo_id="clean_randomized_joint_training",
                                   adapt_to_pi=True, use_delta_joint_actions=True),
    )
    return config, normalize.load(folder)


def validate_actions(actions):
    values = np.asarray(actions)
    if values.shape != (32, 14) or values.dtype.kind != "f" or not np.isfinite(values).all():
        raise ValueError("expected finite decoded 32 x 14 Aloha actions")
    return values


def verified_actions(reply):
    values = validate_actions(reply["actions"])
    # JSON preserves values but not the dtype used by OpenPI's digest.
    for dtype in (np.float64, np.float32):
        array = values.astype(dtype)
        if np.array_equal(array, values) and digest(array) == reply["action_sha256"]:
            return values
    raise ValueError("action digest mismatch")


def verify_repeat(reference, reply):
    for prediction in (reference, reply):
        verified_actions(prediction)
    if any(reference[k] != reply[k] for k in (
            "frame", "prompt", "seed", "device", "images", "token_sha256", "action_sha256")):
        raise ValueError("prediction drift at the recovery fork")


def load(folder, device):
    from openpi.policies.policy_config import create_trained_policy

    config, stats = config_and_stats(folder)
    verify_file(folder / "model.safetensors", WEIGHTS)
    return create_trained_policy(config, folder, norm_stats=stats, pytorch_device=device)


def infer(policy, frame, prompt, seed):
    import torch

    # Record tokens from the actual infer call, after state discretization.
    original = policy._input_transform
    audit = {}

    def trace(inputs):
        audit["prompt"] = inputs["prompt"]
        data = original(inputs)
        mask = data["tokenized_prompt_mask"]
        if mask.all():
            raise ValueError("cannot exclude prompt truncation")
        audit.update(tokens=int(mask.sum()), token_sha256=digest(data["tokenized_prompt"][mask]),
                     images={k: digest(v) for k, v in data["image"].items()})
        return data

    noise = np.random.default_rng(seed).standard_normal((32, 32), dtype=np.float32)
    start = time.monotonic()
    policy._input_transform = trace
    try:
        data = observation(frame, prompt)
        identity = observation_id(frame, data)
        result = policy.infer(data, noise=noise)
    finally:
        policy._input_transform = original
    actions = validate_actions(result["actions"])
    if audit.get("prompt") != prompt:
        raise ValueError("instruction changed before encoding")
    return dict(**audit, frame=frame.name, input_id=identity, seed=seed, action_sha256=digest(actions),
                actions=actions.tolist(), elapsed_s=time.monotonic() - start,
                device=policy._pytorch_device, peak_cuda_bytes=torch.cuda.max_memory_allocated()
                if policy._pytorch_device.startswith("cuda") else 0)


def difference(a, b):
    change = np.abs(validate_actions(a["actions"]) - validate_actions(b["actions"]))
    joints = [*range(6), *range(7, 13)]
    return dict(changed_max=float(change.max()), joint_max_rad=float(change[:, joints].max()),
                gripper_max=float(change[:, [6, 13]].max()))


def compare(policy, folder, out):
    """Reproduce the two live replies and hold the second observation fixed for B-A-B."""
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    case = json.loads((folder / "frame-0.json").read_text())["case"]
    first, second = SUBGOALS[case]
    for index, prompts in enumerate(((first,), (second, first, second))):
        live = json.loads((folder / f"reply-{index}.json").read_text())
        if live["prompt"] != prompts[0] or live["seed"] != 42 + index:
            raise ValueError("unexpected live instruction or seed")
        for j, text in enumerate(prompts):
            reply = infer(policy, folder / f"frame-{index}.npz", text, live["seed"])
            write_json(out / f"prediction-{index}-{j}.json", reply)
            same = live["token_sha256"] == reply["token_sha256"]
            delta = difference(live, reply)
            print(case, index, j, delta, flush=True)
            if live["images"] != reply["images"] or same != (live["prompt"] == text):
                raise ValueError("image or token mismatch")
            if same != (delta["changed_max"] == 0):
                raise ValueError("no instruction effect or replay drift, check device and thread counts")


def replay(policy, folder, out):
    """Both subgoals share the same frame and noise. Repeat the first as a control."""
    import cases

    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    record = json.loads((folder / "frame-0.json").read_text())
    spec = cases.select(record["case"])
    cases.verify_start(spec, record["env"])
    first, second = SUBGOALS[spec["case"]]
    replies = []
    for i, text in enumerate((spec["instruction"], first, second, first)):
        result = infer(policy, folder / "frame-0.npz", text, 42)
        write_json(out / f"prediction-{i}.json", result)
        replies.append(result)
    _, a, b, repeat = replies

    summary = dict(case=spec["case"], device=a["device"], repeat_max=difference(a, repeat)["changed_max"],
                   **difference(a, b),
                   tokens_repeated=a["token_sha256"] == repeat["token_sha256"],
                   tokens_changed=a["token_sha256"] != b["token_sha256"],
                   same_images=all(r["images"] == a["images"] for r in replies),
                   peak_cuda_bytes=repeat["peak_cuda_bytes"])
    write_json(out / "comparison.json", summary)
    print(summary, flush=True)
    if (not summary["same_images"] or not summary["tokens_repeated"] or not summary["tokens_changed"]
            or summary["changed_max"] <= summary["repeat_max"]):
        raise ValueError("no clear instruction effect")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--device", choices=["cpu", "cuda:0"], default="cpu")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--replay", type=Path, nargs="+")
    source.add_argument("--compare", type=Path, nargs="+", help="replay completed two-chunk probes")
    source.add_argument("--pipe", action="store_true", help="read private diagnostic requests on stdin")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.pipe and not args.out:
        parser.error("--compare and --replay require --out")
    if args.pipe:
        # Reserve stdout for replies, including when native libraries print progress.
        stream = os.fdopen(os.dup(1), "w")
        os.dup2(2, 1)
    policy = load(args.checkpoint.resolve(), args.device)
    if not args.pipe:
        check = compare if args.compare else replay
        for folder in args.compare or args.replay:
            check(policy, folder, args.out / folder.name)
    else:
        for line in sys.stdin:
            request = json.loads(line)
            response = infer(policy, Path(request["frame"]), request["prompt"], request["seed"])
            print(json.dumps(response, allow_nan=False), file=stream, flush=True)


if __name__ == "__main__":
    main()

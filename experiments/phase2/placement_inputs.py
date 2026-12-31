"""CPU-only B01 image/state comparisons. Only the real row 648 prediction can be replayed."""
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from experiments.phase2 import finish_recovery as finish, pi05_policy as policy, robotwin_probe as probe
from experiments.phase2.paired_replay import read

OLD, NEW = finish.FORK, finish.FORK + 1
SEED = 42 + OLD
SPLIT = 8
REMAINING = 32 - SPLIT
CONDITIONS = {"original": (OLD, OLD), "images": (NEW, OLD), "state": (OLD, NEW),
              "fresh": (NEW, NEW), "repeat": (NEW, NEW)}


def frame_name(images, state):
    if images == state:
        return f"frame-{images}.npz"
    return f"offline-images-{images}-state-{state}.npz"


def inputs(hold):
    data = {}
    for index, row in ((OLD, OLD * 32), (NEW, OLD * 32 + SPLIT)):
        frame = read(hold / f"frame-{index}.json")
        if (frame["case"] != "B01" or frame["env"]["steps"] != row or frame["env"]["done"]
                or frame["env"]["instruction"] != finish.PROMPT):
            raise ValueError("expected nonterminal B01 placement frames")
        policy.observation(hold / f"frame-{index}.npz", finish.PROMPT)
        data[str(index)] = dict(rgb=frame["rgb"], native=frame["native"])
    return data


def mixed_frame(hold, tmp, images, state):
    """Construct a transient, explicitly non-executable input without any object labels."""
    if images == state:
        return hold / frame_name(images, state)
    a = policy.observation(hold / frame_name(images, images), finish.PROMPT)
    b = policy.observation(hold / frame_name(state, state), finish.PROMPT)
    mixed = tmp / frame_name(images, state)
    np.savez(mixed, state=b["state"], **a["images"])
    probe.write_json(mixed.with_suffix(".json"), dict(offline_only=True, native=b["state"].tolist(),
                     rgb=read(hold / f"frame-{images}.json")["rgb"]))
    return mixed


def check_reply(reply, images, state):
    if (reply["frame"] != frame_name(images, state) or reply["device"] != "cpu"
            or reply["prompt"] != finish.PROMPT or reply["seed"] != SEED or not reply["images"]):
        raise ValueError("wrong placement input, device, prompt or seed")
    return policy.verified_actions(reply)


def difference(a, b):
    delta = np.abs(a - b)
    return dict(joint_max_rad=float(delta[:, [*range(6), *range(7, 13)]].max()),
                left_max=float(delta[:, 6].max()), right_max=float(delta[:, 13].max()))


def summarize(replies, original):
    policy.verify_repeat(original, replies["original"])
    policy.verify_repeat(replies["fresh"], replies["repeat"])
    actions = {}
    profiles = {}
    for name, (images, state) in CONDITIONS.items():
        reply = replies[name]
        values = check_reply(reply, images, state)
        rgb = replies["original" if images == OLD else "fresh"]["images"]
        tokens = replies["original" if state == OLD else "fresh"]["token_sha256"]
        if reply["images"] != rgb or reply["token_sha256"] != tokens:
            raise ValueError("unmatched image or state encoding")
        actions[name] = values[:REMAINING]
        if name != "repeat":
            left = actions[name][:, 6]
            profiles[name] = dict(first_left_over_08=next((i for i, v in enumerate(left, 1) if v > 0.8), None),
                                  left_first=float(left[0]), left_last=float(left[-1]))
    contrasts = {}
    for a, b in (("original", "images"), ("state", "fresh"), ("original", "state"), ("images", "fresh")):
        contrasts[f"{a}_to_{b}"] = difference(actions[a], actions[b])
    contrasts["remaining_to_fresh"] = difference(policy.verified_actions(original)[SPLIT:], actions["fresh"])
    return dict(seed=SEED, profiles=profiles, contrasts=contrasts,
                images_changed=replies["fresh"]["images"] != original["images"],
                state_tokens_changed=replies["fresh"]["token_sha256"] != original["token_sha256"])


def load(hold, out, original):
    if inputs(hold) != read(out / "inputs.json"):
        raise ValueError("placement source observation changed")
    replies = {name: read(out / f"{name}.json") for name in CONDITIONS}
    if summarize(replies, original) != read(out / "comparison.json"):
        raise ValueError("prediction summary changed")
    return replies["fresh"]


def predict(hold, out, original, checkpoint):
    """Write once. On a second call recompute all five predictions and verify the archive."""
    data = inputs(hold)
    verify = out.exists()
    if verify:
        load(hold, out, original)
    else:
        out.mkdir(mode=0o700)
        probe.write_json(out / "inputs.json", data)
    model = policy.load(checkpoint, "cpu")
    replies = {}
    with TemporaryDirectory() as directory:
        for name, (images, state) in CONDITIONS.items():
            frame = mixed_frame(hold, Path(directory), images, state)
            reply = policy.infer(model, frame, finish.PROMPT, SEED)
            check_reply(reply, images, state)
            path = out / f"{name}.json"
            if verify:
                policy.verify_repeat(read(path), reply)
            else:
                probe.write_json(path, reply)
            replies[name] = reply
    summary = summarize(replies, original)
    if not verify:
        probe.write_json(out / "comparison.json", summary)
    policy.verify_repeat(load(hold, out, original), replies["fresh"])
    return summary

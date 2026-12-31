"""Read-only comparison of the first B01 action block after the row 640 fork."""
import argparse
import json
from pathlib import Path

from experiments.phase2 import finish_recovery as finish, pi05_policy as policy
from experiments.phase2.paired_replay import read


def first_block(folder, *, end_frame=finish.FORK + 1):
    """Summarize the audited placement window, including an early native stop."""
    frame = read(folder / f"frame-{end_frame}.json")
    end = frame["env"]
    events = dict(table_contact=None, table_load=None, both_open=None, released_on_table=None)
    load_y = None
    with (folder / "placement.jsonl").open() as stream:
        for steps, sample in enumerate(map(json.loads, stream), 1):
            loaded = sample["table_impulse"] > 0
            opened = min(sample["command"]) > 0.8
            if loaded and load_y is None:
                load_y = sample["xyz"][1]
            for key, seen in (
                ("table_contact", "table" in sample["contacts"]),
                ("table_load", loaded),
                ("both_open", opened),
                ("released_on_table", loaded and opened and set(sample["contacts"]) == {"table"}),
            ):
                if seen and events[key] is None:
                    events[key] = dict(row=sample["row"], step=sample["step"])
            if sample["step"] == end["physics_step"]:
                break
        else:
            raise ValueError("missing end of first placement block")
    red, green, blue = (frame["objects_xyz_wxyz"][f"block{i}"] for i in (1, 2, 3))
    return dict(row=end["steps"], physics=end["physics_step"], physics_added=steps, native_success=end["success"],
                first=events, command=sample["command"],
                measured=[frame["measured"][side]["gripper"] for side in ("left", "right")],
                adjacent_dx_mm=[1000 * (green[0] - red[0]), 1000 * (blue[0] - green[0])],
                adjacent_abs_dy_mm=[1000 * abs(green[1] - red[1]), 1000 * abs(blue[1] - green[1])],
                blue_y_at_load_mm=None if load_y is None else 1000 * load_y,
                blue_y_change_after_load_mm=None if load_y is None else 1000 * (blue[1] - load_y),
                blue_xyz_mm=[1000 * x for x in blue[:3]])


def compare(source, objects, previous, root, placement_source):
    branch = finish.verify_source(source, objects, previous)
    prompt = finish.placement_prompt(placement_source, objects)
    blocks, replies = {}, {}
    for mode, alternative in (("task", None), ("place", prompt)):
        folder = root / mode
        summary = finish.audit(folder, branch, read(root / f"control-{mode}.json"), alternative=alternative)
        if summary != read(folder / "finish.json"):
            raise ValueError("continuation summary drift")
        blocks[mode] = first_block(folder)
        replies[mode] = read(folder / f"reply-{finish.FORK}.json")
    task, place = replies["task"], replies["place"]
    if task["images"] != place["images"] or task["token_sha256"] == place["token_sha256"]:
        raise ValueError("expected identical processed images and different encoded instructions")
    return dict(diagnostic_only=True, seed=task["seed"], prediction=policy.difference(task, place),
                **blocks, green_blue_abs_dy_change_mm=(blocks["place"]["adjacent_abs_dy_mm"][1]
                                                      - blocks["task"]["adjacent_abs_dy_mm"][1]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "objects", "previous", "root", "placement-source"):
        parser.add_argument("--" + name, type=Path, required=True)
    print(json.dumps(compare(**vars(parser.parse_args())), allow_nan=False))

"""Replay B01 up to the missed grasp and compare one audited action chunk per decision."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import cases
from experiments.phase2 import audit_loop, audit_probes, paired_replay as pairs, robotwin_probe as probe
from experiments.phase2.paired_replay import read

FORK = 14


def load_pair(source, objects, predictions, gpt, rua, gpt_objects, rua_objects, provider):
    prefix = audit_loop.audit(source, objects, 38, interrupted=True)
    if prefix["case"] != "B01" or prefix["rows"] != 480:
        raise ValueError("unexpected interrupted prefix")
    frozen = read(gpt / "probe.json")
    if (frozen["case"], frozen["frame"], frozen["rows"], frozen["final"]) != ("B01", FORK, 448, False):
        raise ValueError("wrong fork")
    report = audit_probes.compare(frozen, gpt, gpt_objects, rua, rua_objects, provider, 1)
    if report["preset"] != "lab-decision" or report["gpt"]["op"] != "execute" or report["rua"]["op"] != "execute":
        raise ValueError("expected two tool-free execution decisions")
    replies = {}
    for key, folder in (("gpt", gpt), ("rua", rua)):
        if read(folder / "input-14.json")["content"] != read(source / "input-14.json")["content"]:
            raise ValueError("decision does not correspond to the recorded miss")
        for name in ("frame-14.json", "frame-14.npz"):
            if (folder / name).read_bytes() != (source / name).read_bytes():
                raise ValueError("changed fork frame")
        replies[key] = read(predictions / f"{key}.json")
        pairs.checked_actions(replies[key], FORK, read(folder / "decision-14.json")["instruction"])
    repeat = read(predictions / "repeat.json")
    pairs.checked_actions(repeat, FORK, replies["gpt"]["prompt"])
    if (any(replies["gpt"][k] != repeat[k] for k in ("action_sha256", "token_sha256"))
            or any(r["device"] != "cpu" or not r["images"] or r["images"] != repeat["images"]
                   for r in replies.values())):
        raise ValueError("unstable repeat or inconsistent policy inputs")
    return replies


def restore_miss(worker, source, folder, stopped):
    if worker.args["embodiment"] != ["aloha-agilex"]:
        raise ValueError("expected Aloha-AgileX")
    spec = cases.select("B01")
    worker.env.set_instruction(spec["instruction"])
    frame = probe.capture(worker, spec, folder, 0)
    pairs.verify_frame(read(source / "frame-0.json"), frame)
    journal = folder / "prefix.jsonl"
    with journal.open("x") as stream, (source / "actions.jsonl").open() as original:
        for i in range(FORK):
            probe.execute_chunk(worker, read(source / f"reply-{i}.json")["actions"], 32, stopped, stream)
            if stopped():
                raise InterruptedError("stopped in prefix")
            frame = probe.capture(worker, spec, folder, i + 1)
            pairs.verify_frame(read(source / f"frame-{i+1}.json"), frame)
        with journal.open() as recorded:
            for line in recorded:
                if json.loads(line) != json.loads(next(original)):
                    raise ValueError("prefix plan or physics trace changed")
    return frame


def branch(worker, source, folder, reply, stopped):
    start = restore_miss(worker, source, folder, stopped)
    journal = folder / "actions.jsonl"
    (folder / "prefix.jsonl").rename(journal)
    with journal.open("a") as stream:
        probe.execute_chunk(worker, reply["actions"], 32, stopped, stream)
        if stopped():
            raise InterruptedError("stopped in branch")
        end = probe.capture(worker, cases.select("B01"), folder, FORK + 1)
    rows = [json.loads(line) for line in journal.read_text().splitlines()]
    audit_loop.trace(rows[448:], start["env"], end["env"], reply)
    return dict(distances=pairs.distances(end), env=end["env"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "objects", "predictions", "gpt", "rua", "gpt-objects", "rua-objects", "provider"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--sim-write", action="store_true")
    args = parser.parse_args()
    source = args.source.resolve()
    replies = load_pair(source, args.objects, args.predictions, args.gpt, args.rua,
                        args.gpt_objects, args.rua_objects, args.provider)
    if not args.sim_write:
        print("Verified both decisions and the source prefix.")
        return
    if not args.out:
        parser.error("--sim-write requires --out")
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    root = Path(os.environ["ROBOTWIN_ROOT"]).resolve(strict=True)
    sys.path.insert(0, str(Path(cases.__file__).resolve().parent / "vendor/xr-harness/rap-runtime/src"))
    from rap.adapters.robotwin.worker import Env

    os.chdir(root)
    os.environ["ROBOTWIN_PLANNER"] = "mplib_RRT"
    spec = cases.select("B01")
    deadline = time.monotonic() + 1200

    def stopped():
        return (out / "STOP").exists() or time.monotonic() >= deadline

    summary = dict(diagnostic_only=True, fork=pairs.distances(read(source / "frame-14.json")))
    for key, reply in replies.items():
        if stopped():
            raise InterruptedError("stopped before branch")
        folder = out / key
        folder.mkdir(mode=0o700)
        worker = Env(str(root), spec["task"], spec["config"], spec["seed"], "cuda:0")
        try:
            summary[key] = branch(worker, source, folder, reply, stopped)
        finally:
            worker.close()
    probe.write_json(out / "summary.json", summary)


if __name__ == "__main__":
    main()

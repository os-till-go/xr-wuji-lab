"""Replay one audited observation in a fresh read-only XR session, without an executor."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import time

import cases
from experiments.phase2 import brain, review_run
from experiments.phase2.paired_replay import read
from experiments.phase2.robotwin_probe import write_json


def prepare(source, index, out, *, objects=None, chunks=None, interrupted=False):
    data = review_run.review(source, objects, chunks, interrupted)
    summary = data["summary"]
    if not 0 <= index <= summary["chunks"]:
        raise ValueError("frame outside audited prefix")
    spec = cases.select(summary["case"])
    frame = data["timeline"][index]
    previous = None
    if index:
        before = data["timeline"][index - 1]
        reply = read(source / f"reply-{index-1}.json")
        previous = dict(instruction=reply["prompt"], token_sha256=reply["token_sha256"],
                        executed_rows=frame["rows"] - before["rows"],
                        physics_steps=frame["physics_steps"] - before["physics_steps"])
    final = index == summary["budget"] or read(source / f"frame-{index}.json")["env"]["done"]
    items = brain.content(spec, source, index, previous, final)
    if summary["mode"] == "brain" and items != read(source / f"input-{index}.json")["content"]:
        raise ValueError("cannot reconstruct original Brain observation")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for suffix in ("json", "npz"):
        shutil.copyfile(source / f"frame-{index}.{suffix}", out / f"frame-{index}.{suffix}")
    if brain.content(spec, out, index, previous, final) != items:
        raise ValueError("observation changed during staging")
    encoded = json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
    record = dict(case=spec["case"], frame=index, rows=frame["rows"], final=final,
                  content_sha256=hashlib.sha256(encoded).hexdigest(), diagnostic_only=True)
    write_json(out / "probe.json", record)
    return spec, previous, items, record


def run(source, index, out, *, site=None, preset="xr-brain", **audit_options):
    spec, previous, items, record = prepare(source, index, out, **audit_options)
    if not site:
        return record
    session = brain.Brain(site, out, preset=preset)
    start = time.monotonic()

    def stopped():
        return (out / "STOP").exists() or time.monotonic() - start >= 1200

    result = session.decide(spec, index, previous, stopped, final=record["final"])
    if read(out / f"input-{index}.json")["content"] != items:
        raise ValueError("submitted input differs from audited observation")
    report = dict(record, model=session.model, elapsed_s=time.monotonic() - start, op=result["op"])
    write_json(out / "report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--frame", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--objects", type=Path)
    parser.add_argument("--chunks", type=int)
    parser.add_argument("--budget-interruption", action="store_true")
    parser.add_argument("--brain-site", type=Path, help="submit once to this isolated XR core")
    parser.add_argument("--preset", choices=("xr-brain", "lab-decision"), default="xr-brain")
    args = parser.parse_args()
    result = run(args.run, args.frame, args.out, site=args.brain_site, preset=args.preset, objects=args.objects,
                 chunks=args.chunks, interrupted=args.budget_interruption)
    print(json.dumps(result))

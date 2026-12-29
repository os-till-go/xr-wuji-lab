"""One native Ora ABC simulator trial. Default is a local, read-only preflight."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess

ORA = "3b4afb595d9d7cfd4b77d87a8066e5eedafa77e6"
RIGOR = "48701ce5a242f5ce9e86b107aa5a2bff4448f870"
TASKS = ("grab_specific_object_from_clutter", "sort_lego_blocks", "put_plastic_bottles_in_bin")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def prepare(root, out, task, seed, model, station, record):
    rigor = root / "ora/external/abc-rigor"
    python = root / "envs/abc-sim/.venv/bin/python"
    if out.exists():
        raise FileExistsError("use a fresh output directory, the suite skips existing trials")
    if not python.is_file() or not os.access(python, os.X_OK):
        raise ValueError("missing ABC simulator Python")
    for source, rev in ((root, ORA), (rigor, RIGOR)):
        actual = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True)
        if actual.strip() != rev:
            raise ValueError(f"unexpected checkout at {source}")
    suite = read(root / "ora/playground/suites/abc_crank.json")
    if (suite["abc_rigor"] != RIGOR or suite["station"] != "abc_crank"
            or task not in TASKS or task not in suite["tasks"] or seed not in suite["seeds"]):
        raise ValueError("unknown ABC suite, task or seed")
    if not (1 <= model <= 65535 and 1 <= station <= 65535 and station != model):
        raise ValueError("expected distinct localhost model and ABC station ports")
    cmd = [str(python), "-m", "ora.playground.suite", str(out), "--model", str(model),
           "--stations", str(station), "--tasks", f"^{task}$", "--seeds", str(seed)]
    if record:
        cmd.extend(["--record", str(out / "recordings")])
    return cmd, os.pathsep.join((str(root), str(rigor)))


def summarize(out, task, seed):
    report = read(out / "report.json")
    base = out / task / f"seed-{seed:03d}"
    result = read(base.with_suffix(".json"))
    status = result["status"]
    if (report["trials"] != 1 or set(report["per_task"]) != {task} or result["task"] != task
            or result["seed"] != seed or status not in ("complete", "error")
            or report[status] != 1 or report["success"] != int(bool(result.get("success")))):
        raise ValueError("inconsistent ABC trial")
    summary = dict(benchmark="Ora ABC", task=task, seed=seed, diagnostic_only=True,
                   termination=result.get("termination_reason"))
    if status == "error" and summary["termination"] != "token_limit":
        return dict(summary, outcome="infrastructure_error", success=None, error=result.get("error"))
    rev = result["revisions"]
    if rev["ora"] != ORA or rev["abc_rigor"] != RIGOR or rev["abc_rigor_pinned"] != RIGOR:
        raise ValueError("unmatched runtime revisions")
    if (type(result["success"]) is not bool or not result["prompt"].strip()
            or (summary["termination"] == "token_limit" and result["success"])):
        raise ValueError("invalid ABC outcome")
    steps = base.with_suffix(".steps.jsonl")
    counts = {}
    events = 0
    if steps.exists():
        for line in steps.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            for key in ("output_text_tokens", "output_action_tokens"):
                if type(row[key]) is not int or row[key] < counts.get(key, 0):
                    raise ValueError("invalid cumulative token log")
                counts[key] = row[key]
            events += 1
    return dict(summary, outcome="success" if result["success"] else "failure",
                success=result["success"], prompt=result["prompt"], prompt_updates=result["prompt_updates"],
                chunks=result["chunks"], elapsed_s=result["elapsed_seconds"],
                reasoning_turns=result["reasoning_turns"], debug_events=events,
                last_reported_totals=counts or None, recording=bool(result.get("recording")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="pinned Ora checkout with ABC simulator installed")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--task", choices=TASKS, default=TASKS[0])
    parser.add_argument("--seed", type=int, choices=range(20), default=0)
    parser.add_argument("--model", type=int, default=18371)
    parser.add_argument("--station", type=int, default=8800)
    parser.add_argument("--record", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sim-write", action="store_true", help="use a running private ABC simulation station")
    mode.add_argument("--inspect", action="store_true", help="read one existing suite result only")
    args = parser.parse_args()
    out = args.out.resolve()
    if not args.inspect:
        if not args.root:
            parser.error("supply --root for preflight or simulation")
        root = args.root.resolve(strict=True)
        cmd, paths = prepare(root, out, args.task, args.seed, args.model, args.station, args.record)
        print(shlex.join(cmd), flush=True)
        if not args.sim_write:
            return
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        env = dict(os.environ, PYTHONPATH=paths, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
        subprocess.run(cmd, cwd=root, env=env, check=True)
    summary = summarize(out, args.task, args.seed)
    print(json.dumps(summary, allow_nan=False))
    if summary["success"] is None:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

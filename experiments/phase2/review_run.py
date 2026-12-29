"""Audit a private run, compare matched resets and export local boundary frames."""
import argparse
from html import escape
import json
from pathlib import Path

import cases
from experiments.phase2 import audit_loop, brain, paired_replay as pairs, pi05_policy as policy
from experiments.phase2.robotwin_probe import fixed_plan, write_json


def audit_fixed(folder):
    """Require the original instruction on every task block and a confirmed end."""
    meta = pairs.read(folder / "fixed.json")
    spec = cases.select(meta["case"])
    prompts = fixed_plan(spec, meta["mode"], meta["chunks"])
    if (meta["instruction_sha256"] != spec["instruction_sha256"] or (folder / "session.json").exists()
            or any(folder.glob("decision-*.json")) or any(folder.glob("input-*.json"))):
        raise ValueError("unexpected task or Brain session")
    rows = [json.loads(s) for s in (folder / "actions.jsonl").read_text().splitlines()]
    state = pairs.read(folder / "frame-0.json")["env"]
    cases.verify_start(spec, state)
    count = 0
    for i, prompt in enumerate(prompts):
        if state["done"]:
            break
        call = pairs.read(folder / f"request-{i}.json")
        reply = pairs.read(folder / f"reply-{i}.json")
        frame = f"frame-{i}.npz"
        if (Path(call["frame"]).name != frame or reply["frame"] != frame
                or call["prompt"] != prompt or reply["prompt"] != prompt
                or call["seed"] != 42 + i or reply["seed"] != 42 + i or reply["device"] != meta["device"]):
            raise ValueError("wrong fixed prompt, device, seed or observation")
        after = pairs.read(folder / f"frame-{i+1}.json")["env"]
        audit_loop.trace(rows[state["steps"]:after["steps"]], state, after, reply)
        if (after["steps"] > spec["step_limit"]
                or after["done"] != (after["success"] or after["steps"] == spec["step_limit"])):
            raise ValueError("early or missing native terminal")
        count += 1
        state = after
    for prefix in ("request", "reply", "frame"):
        n = count + int(prefix == "frame")
        if {p.name for p in folder.glob(f"{prefix}-*.json")} != {f"{prefix}-{i}.json" for i in range(n)}:
            raise ValueError("unexpected dispatch history")
    terminal = pairs.read(folder / "terminal.json")
    cause = "done" if state["done"] else "probe_limit"
    if (len(rows) != state["steps"] or terminal["state"] != state or terminal["policy_exited"] is not True
            or pairs.read(folder / "STOP")["cause"] != cause):
        raise ValueError("incomplete or conflicting terminal evidence")
    return dict(case=spec["case"], mode=meta["mode"], chunks=count, budget=len(prompts),
                rows=len(rows), physics_steps=state["physics_step"], success=state["success"], stop=cause)


def review(folder, objects=None, chunks=None, interrupted=False):
    if (folder / "fixed.json").exists():
        if interrupted:
            raise ValueError("budget interruption only applies to Brain runs")
        summary = audit_fixed(folder)
    else:
        if objects is None or not chunks or chunks < 1:
            raise ValueError("Brain review requires --objects and --chunks")
        summary = audit_loop.audit(folder, objects, chunks, interrupted=interrupted)
        summary.update(mode="brain", budget=chunks)
        if interrupted:
            summary["chunks"] = summary["decisions"]
    spec = cases.select(summary["case"])
    timeline = []
    frames = []
    for i in range(summary["chunks"] + 1):
        frame = pairs.read(folder / f"frame-{i}.json")
        state = frame["env"]
        if (frame["case"] != spec["case"] or state["task"] != spec["task"]
                or state["seed"] != spec["seed"] or state["instruction"] != spec["instruction"]):
            raise ValueError("task drift")
        reply = pairs.read(folder / f"reply-{i-1}.json") if i else None
        if reply:
            policy.observation(folder / f"frame-{i-1}.npz", reply["prompt"])
        frames.append(frame)
        timeline.append(dict(index=i, rows=state["steps"], physics_steps=state["physics_step"],
                             instruction=reply["prompt"] if reply else "", success=state["success"],
                             objects_mm=pairs.distances(frame),
                             grippers={s: frame["measured"][s]["gripper"] for s in ("left", "right")}))
    policy.observation(folder / f"frame-{summary['chunks']}.npz", spec["instruction"])
    summary["elapsed_to_last_frame_s"] = (frames[-1]["timestamp_ns"] - frames[0]["timestamp_ns"]) / 1e9
    summary["diagnostic_only"] = True
    return dict(summary=summary, timeline=timeline)


def compare(left, right, first, second):
    a, b = first["summary"], second["summary"]
    modes = (a["mode"], b["mode"])
    if (modes not in (("task", "brain"), ("a", "b")) or a["budget"] != b["budget"]
            or a["case"] != b["case"] or "outcome" in b or not min(a["chunks"], b["chunks"])):
        raise ValueError("need matched task/Brain or A/B runs with equal budgets")
    pairs.verify_frame(pairs.read(left / "frame-0.json"), pairs.read(right / "frame-0.json"))
    for path, info in ((left, a), (right, b)):
        devices = {pairs.read(path / f"reply-{i}.json")["device"] for i in range(info["chunks"])}
        if len(devices) != 1:
            raise ValueError("policy device changed")
    x, y = (pairs.read(folder / "reply-0.json") for folder in (left, right))
    if not x["images"] or x["images"] != y["images"] or x["device"] != y["device"]:
        raise ValueError("preprocessed image or device mismatch")
    if (x["prompt"] == y["prompt"]) != (x["token_sha256"] == y["token_sha256"]):
        raise ValueError("unexpected first prompt tokens")
    delta = policy.difference(x, y)
    if x["prompt"] == y["prompt"] and delta["changed_max"]:
        raise ValueError("same first prompt with prediction drift")
    result = dict(first_block_delta=delta, diagnostic_only=True)
    if modes == ("a", "b"):
        result["b_minus_a_mm"] = []
        for u, v in zip(first["timeline"][1:], second["timeline"][1:]):
            if u["rows"] != v["rows"]:
                break
            left_mm, right_mm = u["objects_mm"], v["objects_mm"]
            result["b_minus_a_mm"].append(dict(rows=u["rows"], objects={
                name: {k: right_mm[name][k] - val for k, val in coords.items()}
                for name, coords in left_mm.items()}))
    return result


def section(folder, data):
    info = data["summary"]
    spec = cases.select(info["case"])
    heading = escape(json.dumps(info, ensure_ascii=False, indent=2))
    yield f"<h2>{spec['case']} · {info['mode']}</h2><pre>{heading}</pre>"
    yield f"<p>{escape(spec['instruction'])}</p>"
    for row in data["timeline"]:
        i = row["index"]
        caption = escape(row["instruction"]) if i else "初态"
        yield f"<article><b>#{i} · 累计 {row['rows']} 行 · {row['physics_steps']} 物理步</b><p>{caption}</p>"
        for image in brain.content(spec, folder, i, None)[1:]:
            yield f'<img width="320" alt="{escape(image["name"])}" src="data:image/png;base64,{image["data"]}">'
        yield "<table><tr><th>物体</th><th>左端距离 mm</th><th>右端距离 mm</th><th>高度 mm</th></tr>"
        for name, item in row["objects_mm"].items():
            yield (f"<tr><td>{escape(name)}</td><td>{item['left_mm']:.1f}</td>"
                   f"<td>{item['right_mm']:.1f}</td><td>{item['z_mm']:.1f}</td></tr>")
        grip = row["grippers"]
        yield (f"</table><p>实测开度 L {grip['left']:.3f} / R {grip['right']:.3f}"
               f" · 裁判 {row['success']}</p></article>")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--against", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--objects", type=Path)
    parser.add_argument("--chunks", type=int)
    parser.add_argument("--budget-interruption", action="store_true")
    args = parser.parse_args()
    runs = [args.run] + ([args.against] if args.against else [])
    data = [review(path, args.objects, args.chunks, args.budget_interruption) for path in runs]
    result = {"runs": data}
    if args.against:
        result["comparison"] = compare(*runs, *data)
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_json(args.out / "review.json", result)
    with (args.out / "index.html").open("x", encoding="utf8") as stream:
        stream.write('<!doctype html><meta charset="utf-8"><title>XR · 回放</title>'
                     '<style>body{max-width:1000px;margin:auto;font:16px system-ui}img{width:33%}'
                     'article,pre{padding:16px;background:#f1f5f8;margin:16px 0}td,th{padding:3px 14px}'
                     'pre{white-space:pre-wrap}</style><h1>动作块边界回放</h1>'
                     '<p>依次为主视角、左腕、右腕。每张图上方为刚执行的指令。中断局仅显示已执行部分。</p>')
        for folder, item in zip(runs, data):
            stream.writelines(section(folder, item))
            print(json.dumps(item["summary"]))


if __name__ == "__main__":
    main()

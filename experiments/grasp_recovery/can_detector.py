"""Offline SAM 3 text-conditioned detections from three public RGB cameras."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np


VIEWS = {"head": "cam_high", "left_wrist": "cam_left_wrist", "right_wrist": "cam_right_wrist"}
PROMPTS = ("beverage can", "plastic box")


def load(checkpoint):
    import torch
    from PIL import Image
    from sam3.model.sam3_image_processor import Sam3Processor
    from sam3.model_builder import build_sam3_image_model

    torch.cuda.set_device(0)
    model = build_sam3_image_model(device="cuda", checkpoint_path=str(checkpoint), load_from_HF=False)
    processor = Sam3Processor(model, device="cuda", confidence_threshold=0.35)

    @torch.inference_mode()
    def detect(images):
        result = {}
        with torch.autocast("cuda", dtype=torch.bfloat16):
            for view, rgb in images.items():
                if rgb.dtype != np.uint8 or rgb.shape != (240, 320, 3):
                    raise ValueError("bad RGB image")
                state = processor.set_image(Image.fromarray(rgb))
                result[view] = {}
                for prompt in PROMPTS:
                    out = processor.set_text_prompt(prompt=prompt, state=state)
                    candidates = []
                    for mask, score in zip(out["masks"], out["scores"]):
                        pixels = mask.detach().cpu().numpy().reshape(240, 320).astype(bool)
                        y, x = np.where(pixels)
                        if len(x) < 12:
                            continue
                        # A coarse colour histogram helps correlate the same can across observations.
                        bins = rgb[pixels].astype(int) // 64
                        hist = np.bincount(bins @ [16, 4, 1], minlength=64) / len(x)
                        candidates.append(dict(cx=float(x.mean()), cy=float(y.mean()), area=len(x),
                                               box=[int(x.min()), int(y.min()), int(x.max()), int(y.max())],
                                               score=float(score.item()), hist=hist.round(4).tolist()))
                    result[view][prompt] = sorted(candidates, key=lambda c: (c["cx"], c["cy"]))
        return result
    return detect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--history", type=Path, help="development archive of frame-N.npz files")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if (args.history is None) != (args.out is None):
        parser.error("use --history with --out")
    import os
    stream = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    detector = load(args.checkpoint)

    def run(path):
        with np.load(path, allow_pickle=False) as arrays:
            images = {view: arrays[key].transpose(1, 2, 0) for view, key in VIEWS.items()}
        rgb = {k: hashlib.sha256(f"{v.dtype}{v.shape}".encode("ascii") + v.tobytes()).hexdigest()
               for k, v in images.items()}
        return dict(frame=path.name, rgb=rgb, detections=detector(images))

    if args.history:
        paths = sorted(args.history.glob("frame-*.npz"), key=lambda p: int(p.stem.split("-")[1]))
        if not paths:
            raise ValueError("missing development RGB")
        with args.out.open("x") as out:
            for frame in paths:
                print(json.dumps(run(frame), allow_nan=False), file=out, flush=True)
    else:
        for line in sys.stdin:
            print(json.dumps(run(Path(json.loads(line)["frame"])), allow_nan=False), file=stream, flush=True)


if __name__ == "__main__":
    main()

"""Encode a sealed simulation's front camera only. Requires ffmpeg."""
import argparse
from pathlib import Path
import subprocess


def encode(source, output):
    # Pipe only indexed RGB frames, never event files, prompts or audio.
    frames = sorted(source.glob("[0-9]" * 8 + "-camera.front.png"))
    if not frames:
        raise ValueError("Missing front camera frames")
    if any(frame.is_symlink() or not frame.is_file() for frame in frames):
        raise ValueError("Expected regular frame files")
    # Physics runs at 250 Hz. Use actual tick deltas for off-cadence endpoints.
    ticks = [int(f.name[:8]) for f in frames]
    with subprocess.Popen([
        "ffmpeg", "-loglevel", "error", "-nostdin", "-n", "-f", "image2pipe",
        "-framerate", "25", "-vcodec", "png", "-i", "-", "-map_metadata", "-1",
        "-an", "-c:v", "libx264", "-threads", "2", "-crf", "20", "-pix_fmt",
        "yuv420p", "-movflags", "+faststart", str(output.resolve()),
    ], stdin=subprocess.PIPE) as proc:
        for frame, tick, end in zip(frames, ticks, ticks[1:] + [ticks[-1] + 12]):
            count = round(end / 10) - round(tick / 10)
            if count:
                proc.stdin.write(frame.read_bytes() * count)
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("ffmpeg failed")
    print(len(frames), "input frames", ticks[0], ticks[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    encode(args.source, args.output)

"""Run XR's observation store and action image formatter offline, using synthetic data."""
import base64
from io import BytesIO
import json
import sys

from PIL import Image

from lab import XR, check_pin


def alignment(clock, offset_ns):
    from observations import ObservationError, SourceKey, Store

    store = Store()
    sources = [SourceKey("fixture", "robot", "state"), SourceKey("fixture", "camera.front", "rgb")]
    for key, clock_id, stamp in zip(sources, ["runtime:unix", clock], [10**9, 10**9 + offset_ns], strict=True):
        store.publish(key, store.begin(key), b"x", timestamp_ns=stamp,
                      clock_id=clock_id, timestamp_source="header", size=1)
    try:
        samples = store.snapshot(sources, max_skew_s=.1, timeout_s=0)
    except ObservationError as exc:
        return exc.code
    if len(samples) != 2:
        raise RuntimeError("incomplete snapshot")
    return "aligned"


def visual(count):
    from robot_toolset_mcp.visual import visual_result

    stream = BytesIO()
    Image.new("RGB", (4, 3), "blue").save(stream, "PNG")
    pixels = base64.b64encode(stream.getvalue()).decode("ascii")
    cameras = ("camera.front", "camera.left_wrist", "camera.right_wrist")
    recording = dict(status="saved", files=[dict(camera=c) for c in cameras],
                     keyframes=[dict(camera=c, data_base64=pixels) for c in cameras[:count]])
    reply = visual_result(dict(status="succeeded", result=dict(recording=recording)))
    feedback = reply.structuredContent["visual_feedback"]
    return [feedback["status"], feedback["error"], sum(block.type == "image" for block in reply.content)]


def main():
    check_pin(XR)
    root = XR / "xr-cerebellum/cerebellum"
    sys.path[:0] = [str(root / "platform"), str(root / "robot_mcp/src")]
    results = dict(same=alignment("runtime:unix", 100_000_000),
                   late=alignment("runtime:unix", 100_000_001),
                   mixed=alignment("robotwin:unix", 0),
                   empty=visual(0), partial=visual(2), complete=visual(3))
    print(json.dumps(results, indent=2))
    if results != dict(same="aligned", late="alignment_unavailable", mixed="clock_unaligned",
                       empty=["unavailable", "No image pixels available.", 0],
                       partial=["unavailable", "Action recording is incomplete", 0],
                       complete=["ready", "", 3]):
        raise SystemExit("Unexpected XR observation behavior")


if __name__ == "__main__":
    main()

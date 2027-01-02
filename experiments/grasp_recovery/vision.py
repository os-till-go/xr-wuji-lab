"""Conservative target identity from the shared 320 x 240 RGB observations."""
from dataclasses import dataclass
import math

import numpy as np


COLORS = ("red", "green", "blue")
CANS = ("left_can", "right_can")
VIEWS = ("head", "left_wrist", "right_wrist")


def valid_images(images):
    return isinstance(images, dict) and all(
        isinstance(images.get(view), np.ndarray) and images[view].dtype == np.uint8
        and images[view].shape == (240, 320, 3) for view in VIEWS)


@dataclass(frozen=True)
class Spot:
    x: float
    y: float
    area: int

    def distance(self, other):
        return math.hypot(self.x - other.x, self.y - other.y)


def component_pixels(mask):
    """Four-connected native-pixel coordinates sampled at stride two."""
    small = mask[::2, ::2].copy()
    height, width = small.shape
    for first_y, first_x in zip(*np.nonzero(small)):
        if not small[first_y, first_x]:
            continue
        small[first_y, first_x] = False
        queue = [(int(first_y), int(first_x))]
        for y, x in queue:
            for ny, nx in ((y-1, x), (y+1, x), (y, x-1), (y, x+1)):
                if 0 <= ny < height and 0 <= nx < width and small[ny, nx]:
                    small[ny, nx] = False
                    queue.append((ny, nx))
        if len(queue) >= 4:
            yield 2 * np.asarray(queue)


def components(mask):
    for coords in component_pixels(mask):
        y, x = coords.mean(axis=0)
        h, w = np.ptp(coords, axis=0) + 2
        yield Spot(float(x), float(y), 4 * len(coords)), int(w), int(h)


def block_spots(image, head):
    rgb = image.astype(np.int16)
    result = {}
    for channel, name in enumerate(COLORS):
        signal = rgb[:, :, channel]
        other = np.maximum(rgb[:, :, (channel+1) % 3], rgb[:, :, (channel+2) % 3])
        mask = (signal > 68) & (signal > 2.6 * other + 10)
        candidates = []
        for spot, w, h in components(mask):
            if head:
                # Full cubes on the work surface. Small clipped fragments cannot establish identity.
                if (not 40 <= spot.area <= 1800 or not 24 < spot.y < 235
                        or max(w, h) > 52 or min(w, h) < 0.48 * max(w, h)
                        or spot.area < 0.48 * w * h):
                    continue
            elif spot.area < 240 or spot.y < 80:
                continue
            candidates.append(spot)
        candidates.sort(key=lambda p: p.area, reverse=True)
        if candidates and (len(candidates) == 1 or candidates[0].area > 3 * candidates[1].area):
            result[name] = candidates[0]
    return result


def visible(images, target):
    """Stateless block visibility for the development skill check."""
    return valid_images(images) and target in block_spots(images["head"], head=True)


def can_instances(data, name):
    out = []
    for obj in data.get(name, []):
        area, score = obj["area"], obj["score"]
        spot = Spot(float(obj["cx"]), float(obj["cy"]), int(area))
        hist = np.asarray(obj["hist"], dtype=float)
        if (hist.shape != (64,) or not np.isfinite(hist).all() or (hist < 0).any()
                or hist.sum() <= 0 or not math.isfinite(score) or score < 0.5
                or area < 64 or not (0 <= spot.x < 320 and 0 <= spot.y < 240)):
            continue
        out.append((spot, hist / hist.sum()))
    return out


class CanIdentity:
    """Bind each initial outer can to an appearance, abstaining on ambiguous matches."""
    def __init__(self):
        self.reference = {}
        self.last = {}
        self.box = None

    def track(self, detections, *, reset=False, update=True):
        blank = {view: {} for view in VIEWS}
        if not isinstance(detections, dict) or any(k not in detections for k in VIEWS):
            return blank
        head = detections["head"]
        cans = sorted(can_instances(head, "beverage can"), key=lambda p: p[0].x)
        boxes = sorted(can_instances(head, "plastic box"), key=lambda entry: entry[0].area, reverse=True)
        if not boxes or len(boxes) > 1 and boxes[0][0].area < 2.5 * boxes[1][0].area:
            return blank
        box = boxes[0][0]
        if self.box and self.box.distance(box) > 30:
            return blank
        if reset:
            if len(cans) != 2:
                return blank
            left, right = cans
            box_x = box.x
            if not (left[0].x + 12 < box_x < right[0].x - 12):
                return blank
            self.box = box
            self.reference = {name: hist for name, (_, hist) in zip(CANS, cans)}
            self.last = {name: p for name, (p, _) in zip(CANS, cans)}
        result = {}
        for view in VIEWS:
            entries = cans if view == "head" else can_instances(detections[view], "beverage can")
            by_name = {}
            for name, reference in self.reference.items():
                ranked = []
                for idx, (p, hist) in enumerate(entries):
                    difference = 0.5 * float(np.abs(reference - hist).sum())
                    if view == "head":
                        distance = p.distance(self.last[name])
                        if distance > 80:
                            continue
                        difference += distance / 250
                    ranked.append((difference, idx, p))
                ranked.sort(key=lambda v: v[0])
                if (ranked and ranked[0][0] <= 0.60
                        and (len(ranked) == 1 or ranked[1][0] - ranked[0][0] >= 0.10)):
                    by_name[name] = ranked[0][1:]
            # One segmentation instance cannot identify two cans.
            result[view] = {name: p for name, (i, p) in by_name.items()
                            if sum(j == i for j, _ in by_name.values()) == 1}
        if update:
            self.last.update(result["head"])
        return result

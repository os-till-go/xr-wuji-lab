"""Block-boundary grasp monitor. Inputs are shared cameras, hand state, commands and receipts."""
from dataclasses import dataclass
import hashlib
import math

import numpy as np

from experiments.grasp_recovery.vision import CanIdentity, Spot, VIEWS, block_spots, can_instances, component_pixels, valid_images


SIDES = ("left", "right")
TASKS = ("blocks_ranking_rgb", "place_cans_plasticbox")
MAX_AGE_NS = 5_000_000_000
OPEN = 0.80
CLOSED = 0.16
MIN_CLOSED_OBSERVATIONS = 3
RETREAT_M = 0.05


def result(state, reason, side=None, anchor=None, **evidence):
    return dict(state=state, reason=reason, eligible=state == "persistent", side=side, target_visible=False,
                target=anchor.target if anchor else None, anchor_row=anchor.row if anchor else None,
                evidence=evidence)


@dataclass
class Anchor:
    row: int
    target: str
    spot: Spot
    xyz: np.ndarray


@dataclass
class Attempt:
    anchor: Anchor
    contact_xyz: np.ndarray
    previous: Spot
    origin: Spot | None = None
    count: int = 0


def distances_to_hand(head, background, targets):
    """The dark, changed silhouette near an object is an association cue, not a wrist ID."""
    rgb = head.astype(np.int16)
    dark = (rgb.max(2) < 55) & (np.ptp(rgb, axis=2) < 22)
    changed = np.max(abs(rgb - background), axis=2) >= 14
    # Changes to shadows and anti-aliased outlines leave isolated dark pixels near a cube.
    parts = [coords for coords in component_pixels(dark & changed)
             if 4 * len(coords) >= 120 and np.ptp(coords, axis=0).max() >= 24]
    if not parts:
        return dict.fromkeys(targets)
    yy, xx = np.vstack(parts).T
    return {name: float(np.hypot(xx - spot.x, yy - spot.y).min()) for name, spot in targets.items()}


class Monitor:
    def __init__(self, task, detect=None):
        if task not in TASKS:
            raise ValueError("unrecognized pilot task")
        self.task = task
        self.detect = detect
        self.cans = CanIdentity()
        self.background = None
        self.row = self.stamp = -1
        self.locked = False
        self.anchors = {}
        self.attempts = {}
        self.accepted_rgb = None
        self.head_targets = set()
        self.previous_wrists = {}

    def _spots(self, images, reset=False, update=True):
        if self.task == TASKS[0]:
            return {v: block_spots(images[v], v == "head") for v in VIEWS}
        detections = self.detect(images) if self.detect else None
        spots = self.cans.track(detections, reset=reset, update=update)
        if detections:
            for view in ("left_wrist", "right_wrist"):
                # An unresolved can or the box can still contradict empty-hand evidence.
                for label in ("beverage can", "plastic box"):
                    for index, (spot, _) in enumerate(can_instances(detections.get(view, {}), label)):
                        spots[view][f"candidate_{label}_{index}"] = spot
        return spots

    @staticmethod
    def _rgb_key(images):
        return tuple(hashlib.sha256(images[view].tobytes()).digest() for view in VIEWS)

    def visible(self, images, target):
        """Only the freshly accepted RGB triplet may supply handback visibility."""
        return (target in self.head_targets and valid_images(images)
                and self._rgb_key(images) == self.accepted_rgb)

    def _gap(self, reason):
        # A missing boundary cannot contribute to continuity or provide a staging pose.
        self.anchors.clear()
        self.attempts.clear()
        self.previous_wrists.clear()
        return result("unknown", reason)

    def _anchor(self, side, spots, distance, xyz):
        """Use the wrist when available, otherwise the head silhouette on that arm's side."""
        wrist = spots[side + "_wrist"]
        candidates = []
        for target, spot in spots["head"].items():
            d = distance[target]
            if d is None or d > max(22, math.sqrt(spot.area)):
                continue
            same_side = spot.x < 148 if side == "left" else spot.x > 172
            if target in wrist or same_side:
                candidates.append((d, target, spot))
        candidates.sort(key=lambda x: x[0])
        if not candidates or len(candidates) > 1 and candidates[1][0] < candidates[0][0] + 12:
            return None
        _, name, spot = candidates[0]
        return Anchor(self.row, name, spot, xyz.copy())

    def _wrist_conflict(self, side, spots, xyz):
        wrist = spots[side + "_wrist"]
        previous, previous_xyz = self.previous_wrists.get(side, ({}, xyz))
        self.previous_wrists[side] = wrist, xyz
        moved = np.linalg.norm(xyz - previous_xyz) >= RETREAT_M
        for name, spot in wrist.items():
            if 100 <= spot.x <= 218 and spot.y >= 165:
                return True
            # A carried object can extend outside the central lower wrist region.
            # A near-field object staying registered to a moving wrist is also a veto.
            prior = previous.get(name)
            if (moved and prior and not name.startswith("candidate_") and spot.y >= 120 and spot.area >= 480
                    and spot.distance(prior) <= 18 and 0.5 <= spot.area / prior.area <= 2):
                return True
        return False

    def _side(self, side, cmd, opening, xyz, spots, distances):
        in_grasp = self._wrist_conflict(side, spots, xyz)
        attempt = self.attempts.get(side)
        anchor = self.anchors.get(side)
        if cmd >= OPEN and opening >= OPEN:
            current = self._anchor(side, spots, distances, xyz)
            if current:
                self.anchors[side] = current
            elif anchor and np.linalg.norm(xyz - anchor.xyz) > 0.16:
                self.anchors.pop(side)
            if attempt:
                self.attempts.pop(side)
                return result("self_recovery", "hand_reopened", side, attempt.anchor)
            return result("normal", "open_hand", side, current)
        if attempt is None:
            if anchor is None or cmd >= 0.65:
                return result("normal" if cmd >= 0.65 else "unknown", "no_identified_closing_target", side)
            spot = spots["head"].get(anchor.target)
            if spot is None or spot.distance(anchor.spot) > 1.25 * math.sqrt(anchor.spot.area):
                self.anchors.pop(side)
                return result("unknown", "closing_target_lost", side, anchor)
            if np.linalg.norm(xyz - anchor.xyz) > 0.17:
                self.anchors.pop(side)
                return result("unknown", "closing_outside_observed_approach", side, anchor)
            attempt = Attempt(anchor, xyz.copy(), spot)
            self.attempts[side] = attempt
        target = attempt.anchor.target
        spot = spots["head"].get(target)
        if spot is None:
            self.attempts.pop(side)
            self.anchors.pop(side, None)
            return result("unknown", "target_occluded_or_ambiguous", side, attempt.anchor)
        limit = max(8., 0.75 * math.sqrt(spot.area))
        step_change = spot.distance(attempt.previous)
        coverage = spot.area / attempt.previous.area
        attempt.previous = spot
        if not 0.5 <= coverage <= 2.0:
            self.attempts.pop(side)
            self.anchors.pop(side, None)
            return result("unknown", "target_extent_changed", side, attempt.anchor)
        if step_change > limit or attempt.origin and spot.distance(attempt.origin) > limit:
            self.attempts.pop(side)
            self.anchors.pop(side, None)
            return result("unknown", "target_moved_or_held", side, attempt.anchor)
        if cmd > CLOSED or opening > CLOSED:
            attempt.count = 0
            attempt.origin = None
            return result("normal", "closure_or_hold_in_progress", side, attempt.anchor)
        if attempt.origin is None:
            attempt.origin = spot
        attempt.count += 1
        displacement = float(np.linalg.norm(xyz - attempt.contact_xyz))
        sep = distances[target]
        apart = sep is not None and sep > max(19., math.sqrt(spot.area))
        clear = displacement >= RETREAT_M and apart and not in_grasp
        evidence = dict(closed_boundaries=attempt.count, travel_m=round(displacement, 5),
                        head_separation_px=round(sep, 2) if sep is not None else None,
                        wrist_pinch_occupied=in_grasp)
        if in_grasp:
            attempt.count = 0
            attempt.origin = None
            return result("unknown", "conflicting_wrist_evidence", side, attempt.anchor, **evidence)
        if attempt.count >= MIN_CLOSED_OBSERVATIONS and clear:
            return result("persistent", "stationary_target_after_empty_retreat", side, attempt.anchor, **evidence)
        return result("suspect", "await_empty_retreat_or_progress", side, attempt.anchor, **evidence)

    def observe(self, *, row, captured_ns, now_ns, images, commands, measured, receipt, block_end):
        self.head_targets.clear()
        self.accepted_rgb = None
        if receipt != "complete":
            self.locked = True
        if self.locked:
            return self._gap("receipt_unconfirmed_dispatch_locked")
        if (type(row) is not int or row < 0 or type(captured_ns) is not int or type(now_ns) is not int
                or captured_ns < 0 or not 0 <= now_ns - captured_ns <= MAX_AGE_NS
                or captured_ns <= self.stamp or row <= self.row or block_end is not True):
            return self._gap("stale_or_unfinished_boundary")
        skipped = self.row >= 0 and row - self.row > 32
        self.row, self.stamp = row, captured_ns
        if skipped:
            return self._gap("missing_intermediate_boundary")
        if not valid_images(images):
            return self._gap("missing_rgb")
        arms = {}
        try:
            for side in SIDES:
                cmd, opening = float(commands[side]), float(measured[side]["gripper"])
                xyz = np.array(measured[side]["end_pose"][:3], dtype=float)
                if (not 0 <= cmd <= 1 or not 0 <= opening <= 1 or xyz.shape != (3,)
                        or not np.isfinite(xyz).all()):
                    return self._gap("invalid_hand_state")
                arms[side] = (cmd, opening, xyz)
        except (TypeError, KeyError, ValueError, IndexError):
            return self._gap("missing_hand_state")
        if self.background is None:
            if row != 0:
                return self._gap("missing_reset_rgb")
            self.background = images["head"].astype(np.int16)
        spots = self._spots(images, reset=row == 0)
        if not spots["head"]:
            return self._gap("no_identified_head_target")
        self.head_targets = set(spots["head"])
        self.accepted_rgb = self._rgb_key(images)
        distances = distances_to_hand(images["head"], self.background, spots["head"])
        observations = [self._side(side, *arms[side], spots, distances) for side in SIDES]
        # Avoid one-handed intervention during ambiguous bilateral manipulation.
        active = [obs for obs in observations if obs["state"] in ("persistent", "suspect")]
        if active:
            side = active[0]["side"]
            other = "right" if side == "left" else "left"
            if len(active) > 1 or min(arms[other][:2]) < OPEN:
                decision = result("unknown", "other_hand_active", side, self.anchors.get(side))
            else:
                decision = active[0]
        else:
            priority = {"self_recovery": 2, "unknown": 1, "normal": 0}
            decision = max(observations, key=lambda obs: priority[obs["state"]])
        decision["target_visible"] = decision["target"] in self.head_targets
        return decision

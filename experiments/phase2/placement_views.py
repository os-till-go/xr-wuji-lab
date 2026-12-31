"""Offline visibility and projection checks on already rendered B01 cameras."""
import math
from pathlib import Path

import numpy as np

from experiments.phase2 import pi05_policy as policy, robotwin_probe as probe
from experiments.phase2.paired_replay import read


def record(env, folder, index):
    """Read the current render buffers without requesting another render or observation."""
    cameras = env.cameras
    head = cameras.static_camera_list[list(cameras.static_camera_name).index("head_camera")]
    handles = dict(head_camera=head, left_camera=cameras.left_camera, right_camera=cameras.right_camera)
    configs = cameras.get_config()
    actors = {key: int(getattr(env, key).actor.per_scene_id) for key in probe.OBJECTS["B01"]}
    arrays, metadata = {}, {}
    for name, role in probe.CAMERAS.items():
        labels = handles[name].get_picture("Segmentation")[..., 1].copy()
        arrays[role] = labels
        metadata[role] = dict(labels=probe.digest(labels),
                              intrinsic=np.asarray(configs[name]["intrinsic_cv"]).tolist(),
                              extrinsic=np.asarray(configs[name]["extrinsic_cv"]).tolist())
    with (folder / f"views-{index}.npz").open("xb") as stream:
        np.savez_compressed(stream, **arrays)
    probe.write_json(folder / f"views-{index}.json", dict(actors=actors, cameras=metadata))


def project(camera, xyz):
    """Project a point and measure a +1 mm world-y perturbation, in native RGB pixels."""
    intrinsic = np.asarray(camera["intrinsic"], dtype=float)
    extrinsic = np.asarray(camera["extrinsic"], dtype=float)
    if (intrinsic.shape != (3, 3) or extrinsic.shape not in ((3, 4), (4, 4))
            or not np.isfinite(intrinsic).all() or not np.isfinite(extrinsic).all()
            or min(intrinsic[0, 0], intrinsic[1, 1]) <= 0):
        raise ValueError("invalid camera calibration")
    points = np.array([xyz, xyz], dtype=float)
    points[1, 1] += 0.001
    homogeneous = intrinsic @ extrinsic[:3] @ np.column_stack((points, np.ones(2))).T
    if not np.isfinite(homogeneous).all() or min(homogeneous[2]) <= 0:
        return None, None
    uv = (homogeneous[:2] / homogeneous[2]).T
    return uv[0].tolist(), math.dist(*uv)


def inspect(folder: Path, index):
    frame = read(folder / f"frame-{index}.json")
    meta = read(folder / f"views-{index}.json")
    actors = meta["actors"]
    if (set(actors) != set(probe.OBJECTS["B01"]) or len(set(actors.values())) != 3
            or any(type(v) is not int or v <= 0 for v in actors.values())):
        raise ValueError("invalid B01 segmentation identities")
    images = policy.observation(folder / f"frame-{index}.npz", frame["env"]["instruction"])["images"]
    result = {}
    with np.load(folder / f"views-{index}.npz", allow_pickle=False) as masks:
        for key, role in policy.CAMERAS.items():
            camera = meta["cameras"][role]
            labels = masks[role]
            if (labels.shape != (240, 320) or labels.dtype.kind not in "ui"
                    or probe.digest(labels) != camera["labels"]):
                raise ValueError("invalid segmentation buffer")
            blocks = {}
            for channel, name in enumerate(probe.OBJECTS["B01"]):
                mask = labels == actors[name]
                count = int(mask.sum())
                xyz = frame["objects_xyz_wxyz"][name][:3]
                center, shift = project(camera, xyz)
                # A color check on the very same RGB pixels helps detect an ID/channel mismatch.
                colors = images[key][:, mask].astype(float)
                dominant = int(np.sum(colors[channel] > np.delete(colors, channel, axis=0).max(axis=0)))
                blocks[name] = dict(pixels=count, dominant_pixels=dominant,
                                    projected_center=center, pixels_per_mm_y=shift)
            result[role] = blocks
    return result

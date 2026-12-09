"""Bounded marching-cubes previews on the canonical MRI voxel grid."""

import base64
import math
from threading import BoundedSemaphore

import nibabel as nib
import numpy as np
from scipy import ndimage
from skimage.measure import marching_cubes

from . import imaging_workspace as ws


DEFAULT_LEVEL = 25
MAX_FACES = 180_000
MAX_GRID = 3_000_000
MAX_AXIS = 256
MAX_LABELS = 256
MAX_CROP_VOXELS = 1024**3
surface_slots = BoundedSemaphore(2)


def _grid_shape(shape, step):
    return (shape + step - 1) // step


def _coarsen(shape, step, spacing, max_cells):
    """Reduce the best sampled physical axis; retain short/thick axes where possible."""
    while True:
        cells = _grid_shape(shape, step)
        if math.prod(map(int, cells)) <= max_cells:
            return
        candidates = np.flatnonzero(cells >= min(8, cells.max()))
        axis = candidates[np.argmin((spacing * step)[candidates])]
        step[axis] *= 2


def _pool(data, step, is_image):
    field = data
    for axis in np.argsort(step)[::-1]:
        width = step[axis]
        if width == 1:
            continue
        length = data.shape[axis]
        starts = np.arange(0, length, width)
        if is_image:
            # Accumulate in double precision even for MRI with an unusual NIfTI scaling.
            field = np.add.reduceat(field, starts, axis=axis, dtype=np.float64)
            lengths = np.diff(np.append(starts, length))
            count_shape = [1, 1, 1]
            count_shape[axis] = -1
            field /= lengths.reshape(count_shape)
            field = field.astype(np.float32)
        else:
            # Preserve isolated voxels and thin labels when a preview needs downsampling.
            field = np.maximum.reduceat(field, starts, axis=axis)
    return np.asarray(field, dtype=np.float32)


def _active_cells(field):
    positive = field > 0
    corner = positive[:-1, :-1, :-1]
    crossing = np.zeros(corner.shape, bool)
    for x, y, z in np.ndindex(2, 2, 2):
        if x or y or z:
            crossing |= corner != positive[x:x+corner.shape[0], y:y+corner.shape[1], z:z+corner.shape[2]]
    return np.count_nonzero(crossing)


def _encode(array, dtype):
    return base64.b64encode(np.ascontiguousarray(array, dtype=dtype)).decode("ascii")


def _surface(data, affine, origin, label, budget, threshold=None):
    shape = np.asarray(data.shape, dtype=np.int64)
    spacing = nib.affines.voxel_sizes(affine)
    step = _grid_shape(shape, MAX_AXIS).clip(min=1)
    _coarsen(shape, step, spacing, MAX_GRID)
    while True:
        field = _pool(data, step, threshold is not None)
        if threshold is None:
            field = field - .5
        else:
            # Normalize in double precision before passing signed float32 values to marching cubes.
            # This also keeps zero-valued background outside when the user selects the low endpoint.
            delta = field.astype(np.float64) - threshold
            if delta.max() <= 0:
                return None
            scale = max(abs(delta.min()), delta.max())
            field = np.asarray(delta / scale, dtype=np.float32)
            field[field == 0] = -np.finfo(np.float32).eps
        # Mirror the intensity across the isovalue at the outer edge. This closes
        # components touching the scan boundary exactly half a voxel beyond its center.
        padded = np.pad(field, 1, mode="edge")
        for axis in range(3):
            sides = padded.swapaxes(0, axis)
            sides[[0, -1]] = -np.abs(sides[[0, -1]])
        active = _active_cells(padded)
        if not active:
            return None
        if active <= budget:
            verts, faces, _, _ = marching_cubes(padded, level=0, gradient_direction="ascent",
                                                allow_degenerate=False)
            if len(faces) <= budget:
                break
            count = len(faces)
        else:
            count = active * 2
        cells = math.prod(field.shape)
        _coarsen(shape, step, spacing, max(1, int(cells * min(.7, budget / count))))

    for axis, length in enumerate(shape):
        starts = np.arange(0, length, step[axis])
        centers = (starts + np.minimum(starts + step[axis], length) - 1) / 2
        # Include the true center of the shorter final block and the ghost cells.
        coordinates = np.r_[-1 - centers[0], centers, 2 * length - 1 - centers[-1]]
        verts[:, axis] = origin[axis] + np.interp(verts[:, axis], np.arange(coordinates.size), coordinates)
    world = nib.affines.apply_affine(affine, verts)
    if np.linalg.det(affine[:3, :3]) < 0:
        faces = faces[:, ::-1]
    return {"label": int(label), "vertices": _encode(world, "<f4"), "faces": _encode(faces, "<u4")}


def image_meshes(image, affine, low, high, level):
    if high <= low:
        low, high = float(image.min()), float(image.max())
    if high <= low:
        return []
    threshold = low + (high - low) * (level / 100)
    mesh = _surface(image, affine, (0, 0, 0), 0, MAX_FACES, threshold)
    return [mesh] if mesh else []


def label_meshes(arrays, affine):
    regions = []
    for channel, volume in sorted(arrays.items()):
        boxes = ndimage.find_objects(volume, max_label=1 if channel else 0)
        for value, box in enumerate(boxes, start=1):
            if box:
                dims = [s.stop - s.start for s in box]
                area = dims[0] * dims[1] + dims[1] * dims[2] + dims[2] * dims[0]
                regions.append((channel or value, volume[box], [s.start for s in box], area, channel))
    if len(regions) > MAX_LABELS or sum(view.size for _, view, _, _, _ in regions) > MAX_CROP_VOXELS:
        ws.fail(422, "该标签图的结构过于复杂，超出三维预览容量")
    meshes = []
    # Reserve at least an octahedron per nonempty structure, then distribute triangles
    # according to bounding-box area. Each label is extracted on its own cropped grid.
    remaining = MAX_FACES - len(regions) * 8
    weights = sum(region[3] for region in regions)
    for label, view, origin, area, channel in regions:
        budget = 8 + remaining * area // weights
        foreground = view if channel else view == label
        mesh = _surface(foreground, affine, origin, label, budget)
        if mesh:
            meshes.append(mesh)
    return meshes

"""Automatic thoracic CT lung-field baseline on the complete RAS image in HU."""
import numpy as np
from scipy import ndimage as ndi

from ..services import ServiceError

METHOD = "ct_lung_threshold"


def availability(case):
    if case.meta.get("intensity_min", case.meta.get("p_low", 0)) > -450:
        return "需要保留 HU 的胸部 CT，当前强度范围没有肺内空气值"
    return None


def _component_sizes(mask):
    components, count = ndi.label(mask)
    sizes = np.bincount(components.ravel(), minlength=count + 1)
    sizes[0] = 0
    return components, sizes


def _disk(radius_mm, spacing):
    rx, ry = np.maximum(1, np.ceil(radius_mm / np.asarray(spacing[:2])).astype(int))
    x, y = np.ogrid[-rx:rx + 1, -ry:ry + 1]
    return (x * spacing[0]) ** 2 + (y * spacing[1]) ** 2 <= radius_mm ** 2


def predict(case):
    reason = availability(case)
    if reason:
        raise ServiceError(422, reason)
    image, spacing = case.image, case.meta["spacing_mm"]
    # Work on a near-2 mm lattice for connectivity; restore exact voxel dimensions afterwards.
    stride = tuple(max(1, round(2 / s)) for s in spacing)
    grid = image[tuple(slice(None, None, step) for step in stride)]
    grid_spacing = np.asarray(spacing) * stride
    close_body = _disk(4.0, grid_spacing)
    mask = np.zeros(grid.shape, bool)
    for z in range(grid.shape[2]):
        layer = grid[:, :, z]
        tissue = ndi.binary_closing(layer > -400, structure=close_body)
        components, sizes = _component_sizes(tissue)
        if sizes.max():
            body = ndi.binary_fill_holes(components == sizes.argmax())
            mask[:, :, z] = body & (layer < -450)

    components, sizes = _component_sizes(mask)
    indices = np.argsort(sizes)[::-1][:2]
    # Reject small bowel-gas or noise components remote from the lung pair.
    keep = [i for i in indices if i and sizes[i] >= max(1, sizes.max() * 0.15)]
    lungs = np.isin(components, keep)
    close_lung = _disk(3.0, grid_spacing)
    for z in range(lungs.shape[2]):
        lungs[:, :, z] = ndi.binary_fill_holes(ndi.binary_closing(lungs[:, :, z], structure=close_lung))

    # Nearest sample in physical position, including the final high-resolution edge.
    axes = [np.minimum((np.arange(n) + step // 2) // step, sampled - 1)
            for n, step, sampled in zip(image.shape, stride, grid.shape)]
    volume = lungs[np.ix_(*axes)].astype(np.uint8)
    if not volume.any():
        raise ServiceError(422, "未识别出肺野，请核对胸部 CT 的扫描范围和 HU")
    return volume, {"algorithm": "HU threshold and 3D connected lung fields",
                    "method_id": METHOD, "threshold_hu": -450, "body_threshold_hu": -400,
                    "stride": list(stride), "foreground_voxels": int(volume.sum()),
                    "limits": "肺实变、胸腔积液及视野截断可能导致边界偏差。"}

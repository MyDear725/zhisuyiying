"""Export a saved revision on the source image's native voxel axes."""

import gzip
import io
import json
from zipfile import ZIP_STORED, ZipFile

import nibabel as nib
import numpy as np

from . import imaging_workspace as ws


def export_revision(conn, version, case, task):
    arrays = ws.volume(conn, version["id"], version["revision"])
    affine = np.asarray(case.meta["orig_affine"], dtype=float)
    canonical = np.asarray(case.meta["canonical_affine"], dtype=float)
    orientation = nib.orientations.ornt_transform(
        nib.orientations.io_orientation(canonical), nib.orientations.io_orientation(affine)
    )
    restored_affine = canonical @ nib.orientations.inv_ornt_aff(orientation, case.image.shape)
    if not np.allclose(affine, restored_affine, rtol=0, atol=2e-3):
        ws.fail(422, "无法核对原影像空间变换")
    run = ws.run_record(version)
    whole_volume = run["coverage"].get("scope") == "volume"
    manifest = run | {
        "protocol": task["protocol"],
        "labels": task["labels"],
        "native_affine_mm": affine.tolist(),
        "native_shape": case.meta["orig_shape"],
        "coverage_coordinates": "Complete native voxel grid" if whole_volume else "Half-open pixel boxes in the canonical display plane",
        "coverage_note": ("已对整卷运行，模型预测的前景类别见 coverage.target_ids。人工修改见 edits。"
                          if whole_volume else "ROI 模式仅覆盖列明的片和框，其他位置的零值表示未推理。人工修改见 edits。"),
        "edits": ws.history(conn, version["id"]),
        "files": {},
    }
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_STORED) as archive:
        for key, volume in arrays.items():
            native = nib.orientations.apply_orientation(volume, orientation)
            if list(native.shape) != list(case.meta["orig_shape"]):
                ws.fail(422, "导出标签与原始影像尺寸不一致")
            image = nib.Nifti1Image(
                native.astype(np.uint8) if native.dtype == bool else native,
                affine,
                dtype=native.dtype if native.dtype != bool else np.uint8,
            )
            image.header.set_xyzt_units("mm")
            name = "labels.nii.gz" if key == 0 else f"label-{key}.nii.gz"
            archive.writestr(name, gzip.compress(image.to_bytes(), compresslevel=3, mtime=0))
            manifest["files"][name] = "exclusive" if key == 0 else key
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return buffer.getvalue()

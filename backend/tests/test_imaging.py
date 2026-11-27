import base64

import nibabel as nib
import numpy as np
import pytest

from app.imaging import (MaskFormatError, decode_mask, encode_mask, extract_slice, insert_slice,
                         orientation_labels, pack_blob, unpack_blob)


@pytest.mark.parametrize("plane", ["sagittal", "coronal", "axial"])
def test_extract_insert_roundtrip(plane):
    vol = np.random.default_rng(0).integers(0, 100, (7, 9, 11)).astype(np.int16)
    out = np.zeros_like(vol)
    n = {"sagittal": 7, "coronal": 9, "axial": 11}[plane]
    for i in range(n):
        insert_slice(out, plane, i, extract_slice(vol, plane, i))
    assert np.array_equal(out, vol)


def test_sagittal_display_convention():
    vol = np.zeros((3, 4, 5), np.uint8)
    vol[1, 3, 4] = 1   # RAS：y 最大 = 最前，z 最大 = 最上
    s = extract_slice(vol, "sagittal", 1)
    assert s.shape == (5, 4)
    assert s[0, 0] == 1  # 显示在左上角：上方 = S，左侧 = A
    lab = orientation_labels(("R", "A", "S"), "sagittal")
    assert lab["top"]["letter"] == "S" and lab["left"]["letter"] == "A"
    assert lab["bottom"]["letter"] == "I" and lab["right"]["letter"] == "P"


def test_canonical_reorientation_preserves_world_position():
    """LPS 存储的影像经 as_closest_canonical 后，同一体素的世界坐标不变（方位来自仿射矩阵）。"""
    data = np.zeros((4, 5, 6), np.float32)
    data[0, 1, 5] = 1
    aff_lps = np.diag([-1.0, -1.0, 1.0, 1.0])
    can = nib.as_closest_canonical(nib.Nifti1Image(data, aff_lps))
    assert nib.aff2axcodes(can.affine) == ("R", "A", "S")
    idx = np.argwhere(np.asarray(can.dataobj) == 1)[0]
    assert np.allclose(aff_lps @ np.array([0, 1, 5, 1]), can.affine @ np.array([*idx, 1]))


def test_mask_codec_and_validation():
    m = np.zeros((3, 4), np.uint8)
    m[1, 2] = 1
    assert np.array_equal(decode_mask(encode_mask(m), 3, 4), m)
    assert np.array_equal(unpack_blob(pack_blob(m), 3, 4), m)
    with pytest.raises(MaskFormatError, match="长度"):
        decode_mask(encode_mask(m), 4, 4)
    bad = base64.b64encode(bytes([0, 2] * 6)).decode()
    with pytest.raises(MaskFormatError, match="取值"):
        decode_mask(bad, 3, 4)
    with pytest.raises(MaskFormatError, match="base64"):
        decode_mask("@@not-base64@@", 3, 4)

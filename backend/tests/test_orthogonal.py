import numpy as np
import pytest

from app.imaging import PLANES, extract_slice, insert_slice, n_slices
from app.orthogonal import sparse_frame


@pytest.mark.parametrize("source", PLANES)
@pytest.mark.parametrize("target", PLANES)
def test_sparse_projection_matches_saved_voxels_in_every_orientation(source, target):
    volume = (np.arange(9 * 13 * 7).reshape(9, 13, 7) % 251).astype(np.uint8)
    sparse = {i: extract_slice(volume, source, i) for i in (1, 4)}
    expected = np.zeros_like(volume)
    for i, values in sparse.items():
        insert_slice(expected, source, i, values)
    for pos in range(n_slices(expected.shape, target)):
        np.testing.assert_array_equal(sparse_frame(volume.shape, source, sparse.items(), target, pos),
                                      extract_slice(expected, target, pos))

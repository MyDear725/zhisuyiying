import io

import nibabel as nib
import numpy as np
import pytest

from app import db, method_registry as registry
from app.config import get_settings
from app.imaging import extract_slice
from app.services import ServiceError
from app.store import load_case


@pytest.fixture()
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path))
    s = get_settings()
    conn = db.connect(s.db_path)
    db.init_schema(conn)
    yield conn, s
    conn.close()


class Upload:
    filename = "target.nii"

    def __init__(self, arr, affine):
        self.file = io.BytesIO(nib.Nifti1Image(arr, affine).to_bytes())


def target(setup, task="msd_task02_heart"):
    arr = np.zeros((13, 16, 7), np.float32)
    arr[3:9, 6:12, 2] = 100
    affine = np.array([[-1.2, .12, 0, 13], [0, .9, -.2, -8], [0, .07, 4.5, 2], [0, 0, 0, 1]])
    return registry.import_target(Upload(arr, affine), task, *setup), arr, affine


def test_import_preserves_oblique_non_cubic_voxels(setup):
    receipt, native, affine = target(setup)
    case = load_case(receipt["case_id"])
    assert case.label is None
    assert case.image.shape == native.shape and case.image.max() == 100
    mapped = np.array(receipt["native_to_canonical"]) @ [3, 6, 2, 1]
    np.testing.assert_allclose(np.array(receipt["canonical_affine"]) @ mapped, affine @ [3, 6, 2, 1], atol=1e-5)
    assert case.image[tuple(mapped[:3].astype(int))] == 100
    assert setup[0].execute("select count(*) from label_versions").fetchone()[0] == 0


def test_single_slice_scope_and_small_focus(setup):
    receipt, _, _ = target(setup)
    case_id = receipt["case_id"]
    image = extract_slice(load_case(case_id).image, "axial", 2)
    ys, xs = np.nonzero(image)
    box = [int(xs.min())-1, int(ys.min())-1, int(xs.max())+2, int(ys.max())+2]
    prompt = dict(plane="axial", slice_index=2, label_value=1, box=box,
                  foreground_points=[[int(xs[0]),int(ys[0])]], background_points=[[box[0],box[1]]])
    result = registry.run_method(case_id, "msd_task02_heart", "seeded_region_growing", prompt, *setup)
    assert result["volume"].sum() == 36
    np.testing.assert_array_equal(extract_slice(result["volume"], "axial", 2), image > 0)
    assert result["coverage"]["slice_indices"] == [2]
    assert result["coverage"]["regions"] == [{"slice_index":2,"label_value":1,"box":box}]
    assert result["coverage"]["target_ids"] == [1]
    assert result["metadata"]["seeds"][0]["foreground_points"] == prompt["foreground_points"]
    with pytest.raises(ServiceError):
        registry.run_method(case_id, "msd_task06_lung", "seeded_region_growing", prompt, *setup)


@pytest.mark.parametrize("dims", [(3,4,5,2),(2,3,4,1)])
def test_undeclared_axis_rejected(dims, setup):
    with pytest.raises(ServiceError):
        registry.import_target(Upload(np.ones(dims,np.float32), np.eye(4)), "amos_mri", *setup)


def test_task_id_scopes_semantics_and_kidney_mapping(setup):
    tables = {t["task_id"]:t for t in registry.tasks()}
    assert tables["msd_task02_heart"]["labels"]["1"] != tables["msd_task06_lung"]["labels"]["1"]
    assert tables["amos_ct_kidneys"]["derived_from"] == {"1":[2,3]}
    assert tables["amos_ct"]["labels"]["2"] == "右肾"
    assert tables["amos_ct"]["modality"] != tables["amos_mri"]["modality"]
    case, _, _ = target(setup,"amos_mri")
    cards=registry.list_methods(case["case_id"], "amos_mri_kidneys", *setup)
    assert cards[0]["available"]
    assert "totalsegmentator_ct" not in {c["method_id"] for c in cards}


def test_high_label_and_single_voxel_foreground():
    from app.segmentation_methods.seeded import segment
    image = np.zeros((11,9,3),np.float32)
    image[5,4,1] = 2
    task = {"labels":{"0":"背景","777":"目标"},"protocol":"exclusive"}
    prompt = {"plane":"axial","slice_index":1,"label_value":777,"box":[2,1,9,8],"foreground_points":[[5,4]]}
    result = segment(image,task,prompt)
    assert result["volume"][5,4,1] == 777 and np.count_nonzero(result["volume"]) == 1


@pytest.mark.parametrize("method", ["bi_jros_direct", "bi_jros_native_scores"])
def test_bijros_native_only_no_support(setup, method):
    receipt, _, _ = target(setup,"oasis_local")
    card = next(c for c in registry.list_methods(receipt["case_id"],"oasis_local",*setup) if c["method_id"]==method)
    assert not card["available"] and "160" in card["reason"]

@pytest.mark.parametrize(("method", "native_scores"), [("bi_jros_direct", False), ("bi_jros_native_scores", True)])
def test_bijros_decode_choice_reaches_worker(setup, monkeypatch, method, native_scores):
    from app import bi_jros
    from app.segmentation_methods import pretrained
    receipt, _, _ = target(setup, "oasis_local")
    requested = []

    def infer(image, *, native_scores):
        requested.append(native_scores)
        return np.zeros(image.shape, np.uint8), {}

    monkeypatch.setattr(pretrained, "availability", lambda *_: None)
    monkeypatch.setattr(bi_jros, "predict", infer)
    result = registry.run_method(receipt["case_id"], "oasis_local", method, {}, *setup)
    assert result["coverage"]["scope"] == "volume"
    assert requested == [native_scores]

def test_multiclass_overlap_and_exclusive_seed_protection():
    from app.segmentation_methods.seeded import segment
    image = np.zeros((9,9,3),dtype=np.float32)
    regions = [{"label_value":v, "box":[2,2,7,7], "foreground_points":[[4,4]]} for v in [2,3]]
    prompt = {"plane":"axial","slice_index":1,"regions":regions}
    classes = {"0":"背景","2":"A","3":"B"}
    result = segment(image,{"labels":classes,"protocol":"overlap"},prompt)
    assert result["volume"]["2"][4,4,1] and result["volume"]["3"][4,4,1]
    with pytest.raises(ServiceError,match="共享前景种子"):
        segment(image,{"labels":classes,"protocol":"exclusive"},prompt)


def test_model_dispatch_sees_only_image(setup,monkeypatch):
    from app import store
    from app.segmentation_methods import pretrained
    receipt, _, _ = target(setup)
    seen = []
    def predict(case, task, method):
        assert case.label is None
        seen.append(method)
        return np.zeros(case.image.shape,np.uint16),{"test_double":True}
    monkeypatch.setattr(store,"load_case",lambda *_:pytest.fail("reference-capable reader called"))
    monkeypatch.setattr(pretrained,"availability",lambda *_:None)
    monkeypatch.setattr(pretrained,"predict",predict)
    result = registry.run_method(receipt["case_id"],"msd_task02_heart","nnunet_v1_heart",{},*setup)
    assert result["coverage"] == {"scope":"volume","plane":"axial","target_ids":[1]}
    assert seen == ["nnunet_v1_heart"]


def test_unsupported_model_class_is_unknown(setup):
    case, _, _ = target(setup,"amos_ct")
    card = next(c for c in registry.list_methods(case["case_id"],"amos_ct",*setup) if c["family"]=="supervised")
    assert card["target_ids"] == list(range(1,15))
    assert card["missing_target_ids"] == [15]


def test_reject_fractional_boxes_and_off_roi_points(setup):
    case, _, _ = target(setup)
    prompt={"plane":"axial","slice_index":2,"label_value":1,"box":[1.5,2,6,8]}
    with pytest.raises(ServiceError):
        registry.run_method(case["case_id"],"msd_task02_heart","seeded_region_growing",prompt,*setup)
    prompt.update(box=[1,2,6,8],foreground_points=[[6,2]])
    with pytest.raises(ServiceError):
        registry.run_method(case["case_id"],"msd_task02_heart","seeded_region_growing",prompt,*setup)


def test_mismatched_frozen_release_does_not_advertise_availability(tmp_path,monkeypatch):
    import sys
    from pathlib import Path
    from app.segmentation_methods import pretrained
    bad_file = tmp_path/"checkpoint"
    bad_file.write_bytes(b"incorrect release")
    monkeypatch.setattr(pretrained,"_paths",lambda method:(Path(sys.executable),tmp_path,[bad_file]*3))
    monkeypatch.setattr(pretrained,"_probe",lambda *args:pytest.fail("invalid weights reached runtime probe"))
    for method in ["nnunet_v2_heart","totalsegmentator_ct"]:
        assert "SHA256" in pretrained.availability(method,(7,11,13),np.eye(4))


def test_axis_permutation_beyond_128_does_not_erase_landmark(setup):
    native = np.zeros((143,11,5),dtype=np.float32)
    native[132,7,1] = 1234
    affine = np.array([[0,0,-4,8],[1.1,0,0,-10],[0,2,0,4],[0,0,0,1.]])
    r = registry.import_target(Upload(native,affine),"msd_task06_lung",*setup)
    case = load_case(r["case_id"])
    assert case.image.shape == (5,143,11)
    point = np.array([132,7,1,1])
    canonical = np.array(r["native_to_canonical"]) @ point
    assert case.image[tuple(canonical[:3].astype(int))] == 1234
    np.testing.assert_array_equal(np.array(r["canonical_to_native"]) @ canonical,point)
    np.testing.assert_allclose(np.array(r["canonical_affine"]) @ canonical,affine @ point,atol=1e-5)


def test_distinct_model_indices_map_to_amos_and_editable_kidney_union():
    from app.segmentation_methods.pretrained import AMOS, remap_amos
    source = {name:100+i for i,name in AMOS.items()}
    source["prostate"] = 115
    original = np.array([0,102,103,106,115],dtype=np.uint16)
    np.testing.assert_array_equal(remap_amos(original,source),[0,2,3,6,0])
    np.testing.assert_array_equal(remap_amos(original,source,{"1":[2,3]}),[0,1,1,0,0])

"""Entrypoint for the model-specific Python environment. Accepts image input only."""
import json
import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np


def nnunet(folder, work):
    import torch
    from nnunet.training.model_restore import load_model_and_checkpoint_files
    from nnunet.inference.segmentation_export import save_segmentation_nifti_from_softmax

    trainer, params = load_model_and_checkpoint_files(str(folder),[0],mixed_precision=True,
                                                       checkpoint_name="model_final_checkpoint")
    trainer.load_checkpoint_ram(params[0],False)
    data,_,props = trainer.preprocess_patient([str(work/"target.nii")])
    with torch.inference_mode():
        scores = trainer.predict_preprocessed_data_return_seg_and_softmax(data,do_mirroring=False,
                    use_sliding_window=True,step_size=0.5,use_gaussian=True,all_in_gpu=False,mixed_precision=True)[1]
    plans = trainer.plans
    if plans.get("transpose_forward") is not None:
        scores = scores.transpose([0]+[int(i)+1 for i in plans["transpose_backward"]])
    export = plans.get("segmentation_export_params",{})
    save_segmentation_nifti_from_softmax(scores,str(work/"result.nii.gz"),props,
                order=export.get("interpolation_order",1),force_separate_z=export.get("force_separate_z"),
                interpolation_order_z=export.get("interpolation_order_z",0))
    padded = np.maximum(data.shape[1:],trainer.patch_size)
    before = ((padded-data.shape[1:])//2)
    return {"framework":"nnunet "+version("nnunet"),"device":torch.cuda.get_device_name(),
            "trainer":type(trainer).__name__,"folds":[0],"tta":False,"postprocessing":"raw_argmax",
            "network_axis_order":"SimpleITK zyx followed by transpose_forward","transpose_forward":plans.get("transpose_forward"),
            "network_shape":list(data.shape[1:]), "patch_size":trainer.patch_size,
            "padding_before":before,"padding_after":padded-data.shape[1:]-before,
            "fusion":"Gaussian sliding windows, step_size=0.5","crop_bbox_zyx":props.get("crop_bbox"),
            "network_spacing_mm":plans["plans_per_stage"][trainer.stage]["current_spacing"],
            "inverse_mapping":"upstream probability resampling, argmax, crop restoration, native NIfTI geometry",
            "original_size_zyx":props["original_size_of_raw_data"],"input_spacing_zyx":props["original_spacing"]}


def _predict_file(predictor, image_file, output_prefix):
    """Use nnU-Net's native single-case preprocessor, predictor and inverse mapping."""
    import torch
    from nnunetv2.inference.export_prediction import export_prediction_from_logits

    config,plans,ds = predictor.configuration_manager,predictor.plans_manager,predictor.dataset_json
    data,_,props = config.preprocessor_class(verbose=False).run_case([str(image_file)],None,plans,config,ds)
    with torch.inference_mode():
        logits = predictor.predict_logits_from_preprocessed_data(torch.from_numpy(np.ascontiguousarray(data)))
    export_prediction_from_logits(logits,props,config,plans,ds,str(output_prefix),num_threads_torch=3)
    shape = np.array(data.shape[1:])
    delta = np.maximum(shape,config.patch_size)-shape
    return {"network_shape":shape,"crop_bbox":props["bbox_used_for_cropping"],
            "shape_before_cropping":props["shape_before_cropping"],
            "padding_before":delta//2,"padding_after":delta-delta//2}


def total(method, folder, work):
    import torch
    import nibabel as nib
    from totalsegmentator.config import setup_nnunet, setup_totalseg, set_config_key
    from totalsegmentator.python_api import totalsegmentator
    from totalsegmentator.map_to_binary import class_map

    setup_nnunet()
    from totalsegmentator import nnunet as total_nnunet
    setup_totalseg()
    set_config_key("send_usage_stats",False)
    task = "total" if method.endswith("_ct") else "total_mr"
    device = "gpu" if torch.cuda.is_available() else "cpu"
    source = nib.load(work/"target.nii")
    transforms = []
    predictor_class = total_nnunet.nnUNetPredictor

    class RecordedPredictor(predictor_class):
        def predict_from_files(self, source, output, **kwargs):
            for path in sorted(Path(source).glob("*_0000.nii.gz")):
                stem = path.name.removesuffix("_0000.nii.gz")
                transforms.append(_predict_file(self,path,Path(output)/stem))

    # A dedicated worker wraps the upstream predictor to observe its actual preprocessed grid.
    total_nnunet.nnUNetPredictor = RecordedPredictor
    try:
        seg = totalsegmentator(source,task=task,fast=True,ml=True,device=device,quiet=True,
                               nr_thr_resamp=1,nr_thr_saving=1)
    finally:
        total_nnunet.nnUNetPredictor = predictor_class
    nib.save(seg,work/"result.nii.gz")
    plans = json.loads(next(folder.glob("*/plans.json")).read_text(encoding="utf-8"))
    config = plans["configurations"]["3d_fullres"]
    return {"framework":"TotalSegmentator "+version("TotalSegmentator"),"task":task,
            "source_label_ids":{name:int(k) for k,name in class_map[task].items()},"device":device,
            "folds":[0],"tta":False,"preset":"fast","network_spacing_mm":[3,3,3],
            "patch_size":config["patch_size"],"preprocessed_inputs":transforms,"input_interpolation":"cubic",
            "network_axis_order":"TotalSegmentator canonical RAS, nnUNet v2 plans transpose",
            "transpose_forward":plans.get("transpose_forward"),"fusion":"nnUNet v2 sliding window, Gaussian",
            "inverse_mapping":"upstream inverse orientation and nearest-neighbor label resampling",
            "weights_directory":folder.name}


def nnunet_v2(folder, work, method):
    import torch
    from safetensors.torch import load_file
    from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor
    from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer
    from nnunetv2.utilities.plans_handling.plans_handler import PlansManager
    from msd_v2 import RELEASES

    _,_,fold,*_ = RELEASES[method]
    plans = PlansManager(json.loads((folder/"plans.json").read_text(encoding="utf-8")))
    config = plans.get_configuration("3d_fullres")
    ds = json.loads((folder/"dataset.json").read_text(encoding="utf-8"))
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    predictor = nnUNetPredictor(tile_step_size=0.5,use_gaussian=True,use_mirroring=False,
                                device=device,perform_everything_on_device=False,allow_tqdm=False)
    network = nnUNetTrainer.build_network_architecture(plans,config,1,plans.get_label_manager(ds).num_segmentation_heads,
                                                       enable_deep_supervision=False)
    tensors = load_file(str(folder/f"fold_{fold}"/"checkpoint_final.safetensors"),device="cpu")
    # The publisher deduplicates shared tensors and records their state-dict aliases in JSON.
    state = json.loads(tensors.pop("__nnunet_checkpoint_state__").numpy().tobytes())
    weights = {key:tensors[entry["name"]] for key,entry in state["network_weights"]["items"]}
    network.load_state_dict(weights,strict=True)
    network.eval()
    predictor.manual_initialization(network,plans,config,[weights],ds,"nnUNetTrainer",None)
    transform = _predict_file(predictor,work/"target.nii",work/"result")
    return {"framework":"nnunetv2 "+version("nnunetv2"),"device":str(device),"folds":[fold],"tta":False,
            "trainer":"nnUNetTrainer","patch_size":config.patch_size,**transform,
            "network_spacing_mm":config.spacing,"network_axis_order":"reader zyx then plans.transpose_forward",
            "transpose_forward":plans.transpose_forward,"fusion":"Gaussian sliding windows, step_size=0.5",
            "inverse_mapping":"official nnU-Net probability resampling, argmax, inverse crop and orientation",
            "native_labels":ds["labels"]}


def jsonable(obj):
    if isinstance(obj,np.ndarray):
        return obj.tolist()
    if isinstance(obj,np.generic):
        return obj.item()
    raise TypeError(type(obj).__name__)


if __name__ == "__main__":
    method, model_dir, work_dir = sys.argv[1:]
    folder,work = Path(model_dir),Path(work_dir)
    if method == "nnunet_v2_oasis":
        from oasis_nnunet import run_worker
        receipt = run_worker(folder,work,_predict_file)
    elif method.startswith("nnunet_v2"):
        receipt = nnunet_v2(folder,work,method)
    elif method.startswith("nnunet_v1"):
        receipt = nnunet(folder,work)
    else:
        receipt = total(method,folder,work)
    (work/"receipt.json").write_text(json.dumps(receipt,default=jsonable),encoding="utf-8")


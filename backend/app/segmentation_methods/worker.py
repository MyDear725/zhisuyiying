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


def total(method, folder, work):
    import os
    import torch
    import nibabel as nib
    from totalsegmentator.config import setup_totalseg, set_config_key
    from totalsegmentator.python_api import totalsegmentator
    from totalsegmentator.map_to_binary import class_map

    setup_totalseg()
    set_config_key("send_usage_stats",False)
    task = "total" if method.endswith("_ct") else "total_mr"
    device = "gpu" if torch.cuda.is_available() else "cpu"
    source = nib.load(work/"target.nii")
    seg = totalsegmentator(source,task=task,fast=True,ml=True,device=device,quiet=True,
                           nr_thr_resamp=1,nr_thr_saving=1)
    nib.save(seg,work/"result.nii.gz")
    plans = json.loads(next(folder.glob("*/plans.json")).read_text(encoding="utf-8"))
    config = plans["configurations"]["3d_fullres"]
    return {"framework":"TotalSegmentator "+version("TotalSegmentator"),"task":task,
            "source_label_ids":{name:int(k) for k,name in class_map[task].items()},"device":device,
            "folds":[0],"tta":False,"preset":"fast","network_spacing_mm":[3,3,3],
            "patch_size":config["patch_size"],"crop_bbox":None,
            "network_axis_order":"TotalSegmentator canonical RAS, nnUNet v2 plans transpose",
            "transpose_forward":plans.get("transpose_forward"),"fusion":"nnUNet v2 sliding window, Gaussian",
            "inverse_mapping":"upstream inverse orientation and nearest-neighbor label resampling",
            "weights_directory":folder.name}


def jsonable(obj):
    if isinstance(obj,np.ndarray):
        return obj.tolist()
    if isinstance(obj,np.generic):
        return obj.item()
    raise TypeError(type(obj).__name__)


if __name__ == "__main__":
    method, model_dir, work_dir = sys.argv[1:]
    folder,work = Path(model_dir),Path(work_dir)
    receipt = nnunet(folder,work) if method.startswith("nnunet") else total(method,folder,work)
    (work/"receipt.json").write_text(json.dumps(receipt,default=jsonable),encoding="utf-8")


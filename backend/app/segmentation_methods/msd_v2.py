"""Pinned, single-fold MIC-DKFZ Hub releases for the MSD image protocols."""
from pathlib import Path

RELEASES = {
    "nnunet_v2_heart": ("Dataset002_Heart","heart",0,"d4cbdf8c1b3fea2339b2647673994458ca11ffe5",
        "f4edb7933760b06312042e98efdb1cc48595cd88f3795dc9fd49fe8a5edabe1f",
        "df9c24336067a89fa59fbcf00780f696b801be1f8ae32264f8d8c99d898726b0","4252f593a1b1f9db9e7da3d34d40ca81964ff32cb458a90d7f37831f03a868d6"),
    "nnunet_v2_lung": ("Dataset006_Lung","lung",1,"583a9ce1f8ca59023671a367c09a83595a075b83",
        "84d079f924028774d653af0a887a7e5b2f39e48310f8749d0e24ac8be68236fd",
        "0bf77b6255bc0009400c33c90752f3f1e47f60b348b276e2732ad54d281f0e36","71a18259347138707a236887b7b504324a6f7c5c022d72ae92b5e65ab66b916b"),
    "nnunet_v2_hippocampus": ("Dataset004_Hippocampus","hippocampus",0,"8ae0a40d04264b3f47acb769506a0a6d7ad4b79b",
        "b1f277c76d043d5ecd24e1e8f86f42c56799ac97a60f85d497226b522ddd625f",
        "e96a86f844148677db33cb07f96ad58ac3ccc101593b36a233aa2341f3216b90","12f7e755af7c3ae811ab7a4e9e6942e2b2c46715a02625453ae3b656cc76c6d8")
}
TRAINER = "nnUNetTrainer__nnUNetPlans__3d_fullres"


def source(method):
    _,name,_,revision,*_ = RELEASES[method]
    return f"https://huggingface.co/MIC-DKFZ/nnUNet_msd-{name}/tree/{revision}"


def model_files(root, method):
    dataset,_,fold,*_ = RELEASES[method]
    model = Path(root)/dataset/TRAINER
    return model,[model/f"fold_{fold}"/"checkpoint_final.safetensors", model/"plans.json", model/"dataset.json"]


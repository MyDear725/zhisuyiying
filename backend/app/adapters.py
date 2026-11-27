"""数据集格式适配器：把不同来源/目录结构的数据集，统一成“影像-标签文件对”列表交给流水线。

接入新格式：继承 DatasetAdapter，实现 prepare() 与 pairs()，然后调用 register_adapter(MyAdapter())。
流水线之后的步骤（配对校验、方向规范化、切片筛选、分组、检索索引、入库）对所有格式相同。
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path

from .config import Settings


class DatasetAdapter(ABC):
    format: str = ""
    description: str = ""

    @abstractmethod
    def prepare(self, settings: Settings, cfg: dict, archive: Path | None, skip_extract: bool, report: dict) -> Path:
        """获取数据（下载/本地包/本地目录）并返回数据根目录。"""

    @abstractmethod
    def pairs(self, root: Path, cfg: dict, report: dict) -> list[dict]:
        """返回 [{"image": 相对路径, "label": 相对路径}]，同时在 report["file_counts"] 中记录文件统计。"""


def _rel(p: str) -> str:
    return p[2:] if p.startswith("./") else p


class MSDAdapter(DatasetAdapter):
    """Medical Segmentation Decathlon 格式：tar 包内 <root>/dataset.json + imagesTr/ + labelsTr/ (+ imagesTs/)。"""
    format = "msd"
    description = "MSD 格式（dataset.json + imagesTr/labelsTr，tar 数据包，下载或本地）"

    def prepare(self, settings, cfg, archive, skip_extract, report):
        from .pipeline import acquire_archive, safe_extract
        extract_dir = settings.raw_dir / "extracted"
        local = cfg["dataset"].get("local_archive")
        if archive is None and local:
            archive = Path(local)
        if not skip_extract or not extract_dir.is_dir():
            src = acquire_archive(settings, cfg, archive, report)
            safe_extract(src, extract_dir, report)
        return extract_dir / cfg["dataset"]["root_dir_in_archive"]

    def pairs(self, root, cfg, report):
        ds_json = root / "dataset.json"
        if not ds_json.is_file():
            raise FileNotFoundError(f"解压后未找到 dataset.json：{ds_json}")
        ds = json.loads(ds_json.read_text(encoding="utf-8"))
        report["dataset_json"] = {k: ds.get(k) for k in ("name", "description", "reference", "licence",
                                                         "relase", "tensorImageSize", "modality", "labels",
                                                         "numTraining", "numTest")}
        files_tr = sorted(p.name for p in (root / "imagesTr").glob("*.nii.gz"))
        files_lab = sorted(p.name for p in (root / "labelsTr").glob("*.nii.gz"))
        files_ts = sorted(p.name for p in (root / "imagesTs").glob("*.nii.gz"))
        listed = {Path(_rel(e["image"])).name for e in ds["training"]}
        report["file_counts"] = {
            "imagesTr": len(files_tr), "labelsTr": len(files_lab), "imagesTs": len(files_ts),
            "dataset_json_training_entries": len(ds["training"]), "dataset_json_test_entries": len(ds.get("test", [])),
            "imagesTr_not_in_dataset_json": sorted(set(files_tr) - listed),
            "labelsTr_without_image": sorted(set(files_lab) - set(files_tr)),
        }
        report["imagesTs_usage"] = "imagesTs 无公开标签，未用于任何评分题库或检索库。"
        return [{"image": e["image"], "label": e["label"]} for e in ds["training"]]


class NiftiFolderAdapter(DatasetAdapter):
    """本地目录格式：<local_dir>/imagesTr/*.nii.gz 与 <local_dir>/labelsTr/*.nii.gz，按同名文件配对。
    适合教师接入自己整理（且有权使用）的数据。不复制、不修改原始文件。"""
    format = "nifti_folder"
    description = "本地目录（imagesTr/ 与 labelsTr/ 同名 .nii.gz 配对）"

    def prepare(self, settings, cfg, archive, skip_extract, report):
        root = Path(cfg["dataset"]["local_dir"]).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"本地数据目录不存在：{root}")
        report["archive_source"] = f"local_dir:{root}"
        return root

    def pairs(self, root, cfg, report):
        imgs = sorted(p.name for p in (root / "imagesTr").glob("*.nii.gz") if not p.name.startswith("."))
        labs = sorted(p.name for p in (root / "labelsTr").glob("*.nii.gz") if not p.name.startswith("."))
        report["file_counts"] = {"imagesTr": len(imgs), "labelsTr": len(labs), "imagesTs": 0,
                                 "imagesTr_without_label": sorted(set(imgs) - set(labs)),
                                 "labelsTr_without_image": sorted(set(labs) - set(imgs))}
        return [{"image": f"imagesTr/{n}", "label": f"labelsTr/{n}"} for n in imgs if n in set(labs)]


ADAPTERS: dict[str, DatasetAdapter] = {}


def register_adapter(adapter: DatasetAdapter) -> None:
    if not adapter.format:
        raise ValueError("适配器必须声明 format")
    ADAPTERS[adapter.format] = adapter


register_adapter(MSDAdapter())
register_adapter(NiftiFolderAdapter())


def adapter_list() -> list[dict]:
    return [{"format": a.format, "description": a.description} for a in ADAPTERS.values()]

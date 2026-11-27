"""自动勾画（候选标签）服务接口。

标签来源（label_versions.source）：
  dataset_gt         数据集原始人工标注（已核验，可作为评分答案）
  auto_candidate     算法生成或外部导入的候选标注（未经复核，禁止作为评分答案）
  reviewed_label     教师复核确认后的标注（可作为评分答案）
  student_submission 学生作答（存放于 attempt_masks 表，不进入 label_versions）

当前版本：
  * 未接入深度学习分割模型（DeepModelService.available = False）。
    没有找到同时满足"适用于该数据、许可清楚、已在本数据上验证"的模型，
    因此不宣称提供可靠的自动海马分割。
  * 提供一个透明的基线候选生成器 RetrievalLabelTransfer：对每张切片检索
    学习参考库中最相似的 k 张切片（排除自身），将其"他人影像的"标准掩膜按最近邻
    缩放到当前尺寸后多数投票。它从不读取目标病例自身的 GT。结果质量有限，
    只能作为教师修改的起点，必须复核后才能成为正式答案。
"""
from __future__ import annotations

from typing import Protocol

import numpy as np
from skimage.transform import resize

from .imaging import n_slices
from .retrieval import RetrievalIndex, compute_feature
from .store import CaseVolume, load_case


class SegmentationService(Protocol):
    method_id: str
    display_name: str
    available: bool
    description: str

    def predict_slices(self, case: CaseVolume, plane: str) -> dict[int, np.ndarray]:
        """返回 {切片索引: 二值掩膜（显示坐标）}。"""
        ...


class DeepModelService:
    method_id = "deep_model_unconfigured"
    display_name = "深度学习分割模型（未接入）"
    available = False
    description = ("预留接口。接入前需要：适用于局部海马 MRI 的模型、清晰的许可、"
                   "在独立评估集上的验证报告。当前版本未接入任何模型。")

    def predict_slices(self, case: CaseVolume, plane: str) -> dict[int, np.ndarray]:
        raise RuntimeError("未配置深度学习分割模型")


class RetrievalLabelTransfer:
    method_id = "retrieval_label_transfer_v1"
    display_name = "检索标签迁移基线"
    available = True
    description = ("对每张切片检索参考库中 k 张最相似切片（排除同一影像），"
                   "将其标准掩膜按最近邻缩放并多数投票。质量有限，仅供教师修改。")

    def __init__(self, index: RetrievalIndex, retrieval_cfg: dict, target_cfg: dict, k: int = 3):
        self.index = index
        self.cfg = retrieval_cfg
        self.fg = target_cfg["foreground_labels"]
        self.target = target_cfg["id"]
        self.k = k

    def predict_slices(self, case: CaseVolume, plane: str) -> dict[int, np.ndarray]:
        meta = case.meta
        h, w = case.slice_hw(plane)
        out: dict[int, np.ndarray] = {}
        for i in range(n_slices(case.image.shape, plane)):
            q = compute_feature(case.image_slice(plane, i), meta["p_low"], meta["p_high"], self.cfg)
            hits = self.index.search(q, plane=plane, modality=meta["modality"], target=self.target,
                                     exclude_case_ids={case.case_id}, k=self.k)
            if not hits:
                out[i] = np.zeros((h, w), np.uint8)
                continue
            votes = np.zeros((h, w), np.float32)
            for hit in hits:
                m = self.index.transfer_mask(hit["row"])
                if m is None:  # 旧索引没有预存掩膜时回退到读取病例
                    m = load_case(hit["case_id"]).target_slice(plane, hit["slice_index"], self.fg)
                votes += resize(m.astype(np.float32), (h, w), order=0, anti_aliasing=False,
                                preserve_range=True)
            out[i] = (votes > len(hits) / 2).astype(np.uint8)
        return out

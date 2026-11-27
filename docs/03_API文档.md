# API 文档

服务启动后，可在 http://127.0.0.1:8000/docs 查看自动生成的交互式 OpenAPI 文档。以下为接口约定摘要。

## 通用约定

- 所有接口前缀为 `/api`，返回 JSON（缩略图返回 PNG）。错误格式：`{"detail": "中文错误说明"}`。
- 状态码：`404` 不存在或未发布；`403` 无权限（教师接口、非参考病例的标签、测验中的提示）；`409` 状态冲突（未提交时查看结果、重复提交、答案版本变化、提示顺序）；`413` 请求体过大（默认上限 2 MiB）；`422` 参数或掩膜格式错误。
- **掩膜编码**：行优先的 uint8 数组，每像素 1 字节，取值 0/1，整体做 base64 编码。长度必须等于 `height × width`。
- **标签编码**（参考库、结果页 `gt_parts`）：同上格式，取值 0 = 背景、1 = 海马前部、2 = 海马后部。误差图 `error_map` 取值 0 = 背景一致、1 = 正确覆盖、2 = 漏画、3 = 多画。
- 坐标：切片按显示约定排列（矢状面：行从上 S 到下 I，列从左 A 到右 P），`slice_index` 为矢状面 x 索引（RAS+ 规范化后）。
- 教师接口需要请求头 `X-Demo-Role: teacher`（演示用，不是安全机制）。

## 学生接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查，提示数据是否已初始化 |
| GET | `/api/meta` | 产品定位、数据集与许可、切面、训练目标、分组说明、自动勾画服务状态 |
| GET | `/api/home` | 首页统计（来自真实记录）与前 3 条复习推荐 |
| GET | `/api/exercises?filter=all\|todo\|done\|favorite\|mistake&mode=all\|practice\|exam` | 已发布题目列表及学习状态 |
| GET | `/api/exercises/{id}` | 题目详情（尺寸、间距、方位、目标切片、答案标签版本 ID；**不含答案**） |
| GET | `/api/exercises/{id}/slices/{i}` | 第 i 张切片的原始强度（`data`）、分位数、方位（不含标签） |
| GET | `/api/thumbs/{case_id}/{i}.png` | 缩略图（仅影像） |
| POST | `/api/exercises/{id}/attempts` `{"new": false}` | 恢复进行中的作答，或新建一次作答；`new: true` 时丢弃草稿重新开始 |
| GET | `/api/exercises/{id}/attempts` | 本题全部作答 |
| GET | `/api/attempts/{aid}` | 作答状态、草稿掩膜、提示记录 |
| PUT | `/api/attempts/{aid}/draft` | 保存草稿（请求体见下） |
| POST | `/api/attempts/{aid}/hints` `{"level":1\|2\|3,"slice_index":n}` | 使用提示（须按顺序；测验模式返回 403） |
| POST | `/api/attempts/{aid}/submit` | 提交并评分（请求体同草稿） |
| GET | `/api/attempts/{aid}/result` | 评分结果（仅提交后可用） |
| GET | `/api/compare?a={aid}&b={aid}` | 同题两次作答对比 |
| GET | `/api/history` | 全部已提交作答（按时间）与未提交草稿 |
| GET | `/api/bookmarks?kind=favorite\|mistake` | 收藏/错题列表 |
| PUT / DELETE | `/api/bookmarks/{id}/{kind}` | 加入/移出收藏或错题本 |
| GET | `/api/review/recommendations` | 复习推荐（包含规则说明与每条理由） |
| GET | `/api/reference/cases` | 学习参考库病例列表 |
| GET | `/api/reference/cases/{case_id}` | 参考病例详情（逐切片面积统计） |
| GET | `/api/reference/cases/{case_id}/slices/{i}` | 参考切片影像 + 标准标签（仅参考库病例，其余返回 403） |
| GET | `/api/reference/cases/{case_id}/slices/{i}/similar?k=4` | 以参考切片为查询的相似检索 |

### 草稿 / 提交请求体

```json
{
  "label_version_id": 1,
  "masks": [
    {"slice_index": 12, "height": 35, "width": 51, "mask": "<base64>"}
  ]
}
```

校验规则：`label_version_id` 必须等于作答创建时绑定的版本；`slice_index` 必须是该题的目标切片且不得重复；高宽必须与切片一致；base64 合法、长度正确、取值只能是 0/1。提交时，未包含的目标切片按空掩膜计 0 分。

### 提示响应（level 1 / 2）

```json
{
  "level": 1,
  "query_slice_index": 12,
  "method": {"id": "intensity_hog_cosine_v1", "description": "…", "excluded": "…", "score_note": "余弦相似度未经校准…"},
  "references": [
    {"case_id": "hippocampus_163", "slice_index": 12, "cosine": 0.8402, "rank": 1, "relative_to_top1": 1.0,
     "image": {"height": 35, "width": 51, "data": [...]}, "labels": "<仅 level 2 返回>"}
  ]
}
```

level 3 返回 `teaching_note`（教师编写的观察要点）。

### 结果响应（摘要）

```json
{
  "summary": {"dice": 0.80, "iou": 0.67, "pred_area_mm2": 471.0, "gt_area_mm2": 703.0, "area_diff_mm2": -232.0,
              "area_diff_pct": -33.0, "missed_fraction": 0.33, "extra_fraction": 0.0, "area_unit": "mm²"},
  "feedback": [{"rule": "R4", "level": "warn", "text": "存在漏画区域：…"}],
  "slices": [{"slice_index": 12, "dice": 1.0, "student_mask": "…", "gt_mask": "…", "gt_parts": "…", "error_map": "…",
              "parts": {"anterior": {"recall": 1.0}, "posterior": {"recall": 1.0}}}],
  "label_version": {"source": "dataset_gt", "version": 1, "review_status": "verified"},
  "max_hint_level": 3, "metric_note": "…"
}
```

## 教师接口（`X-Demo-Role: teacher`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/admin/import-status` | 导入报告 + 数据库计数 + 最近导入记录 |
| GET | `/api/admin/exercises` | 全部题目（含停用），以及答案标签信息、说明和作答统计 |
| PATCH | `/api/admin/exercises/{id}` | 修改 `status`、`title`、`instructions`、`teaching_note`、`answer_label_version_id`（只接受已核验的 dataset_gt 或已确认的 reviewed_label） |
| GET | `/api/admin/exercises/{id}/preview/{i}` | 切片 + 当前评分答案掩膜 + 前/后部标签 |
| GET | `/api/admin/stats` | 各题作答次数、平均/最低/最高 Dice、辅助作答数、各级提示使用次数 |
| GET | `/api/admin/segmentation/services` | 自动勾画服务列表与可用性 |
| GET | `/api/admin/cases/{case_id}/labels` | 病例的全部标签版本、审核记录、被哪些题目用作答案 |
| POST | `/api/admin/cases/{case_id}/candidates/generate` | 用检索标签迁移基线生成候选（`auto_candidate/pending`） |
| POST | `/api/admin/cases/{case_id}/candidates/import` | multipart 上传 `.nii/.nii.gz` 候选（`file`, `method`）；必须与原始影像尺寸和仿射矩阵一致 |
| GET | `/api/admin/labels/{lv}/slices/{i}` | 标签切片 + 数据集 GT 对照 + Dice |
| PUT | `/api/admin/labels/{lv}/slices/{i}` | 修改候选切片（仅限待复核的候选） |
| POST | `/api/admin/labels/{lv}/approve` `{"note":""}` | 确认候选，生成新的 `reviewed_label` 版本 |
| POST | `/api/admin/labels/{lv}/reject` `{"note":""}` | 驳回候选 |

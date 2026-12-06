# 多器官标注接口 v2
所有路径以 /api/admin 为前缀，使用现有教师演示角色。显示片号为 API 索引加一。所有矩形是当前切面显示像素坐标 [x0,y0,x1,y1)，mask 为该矩形内按行排列的 uint8 0/1 Base64。评估参考只在评分请求中加载。

|路径|行为|
|---|---|
|GET /imaging/tasks|tasks, cases, runs 列表|
|POST /cases/import-target|multipart image、task_id；单个三维 NIfTI|
|GET /methods|按 case_id、task_id 获取 methods|
|POST /segmentation/whole-volume-runs|工作台初稿入口。仅提交 case_id、task_id、method_id、request_id，所选方法必须能无提示覆盖整卷。提交返回 run_id、status，成功后轮询取得独立的 label_version_id。相同请求编号可安全重试。|
|POST /segmentation/runs|兼容既有研究流程，允许 prompt，可生成有限范围版本。|
|GET /segmentation/runs/{run_id}|查看执行回执|
|GET /imaging/frame|case_id、task_id、plane、slice_index；可附 label_version_id、label_value。返回原图切面、当前/初始二值轮廓、保护区域、方向和修订号|
|POST /corrections/preview|case_id、task_id、label_version_id、expected_revision、plane、slice_index、label_value、box、intent、mode。外发需 consent_external=true。返回 preview_id、regions、citations、tool_receipts；source_edit_id 可引用本版本同类相邻片修改|
|POST /corrections/score 或 /corrections/accept|preview_id、expected_revision、accepted_region_ids、manual_add/remove 可选 {bbox,mask}。accept 另带 request_id 及可选 mask_digest；409 表示版本冲突、410 表示预览失效|
|GET /imaging/versions/{id}/history|history 含 revision、plane、slice_index、label_value、edit_id|
|GET /imaging/versions/{id}/export|下载当前修订的 ZIP，含原始方向的 NIfTI、类别映射、方法覆盖范围及修订清单。|
|POST /imaging/versions/{id}/restore 或 /finish 或 /reopen|restore 带 revision、expected_revision、request_id。reopen 带 request_id，返回新 label_version_id。|

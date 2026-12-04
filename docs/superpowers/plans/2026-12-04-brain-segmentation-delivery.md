# 智溯医影多方法分割与智能纠错开发计划

**目标**　从一份脑 MRI 出发，用户可以选择适用方法生成真实初稿，框一次，让单助手根据影像和知识给出逐处可接受、可撤销的建议。

**架构与技术栈**　沿用 React、TypeScript、Vite、FastAPI、SQLite 和本地影像存储。推理、纠错提议、保存和独立评分分开。先读[软件设计书](../specs/2026-12-04-brain-segmentation-review-design.md)。支持 Superpowers 的执行器可使用 executing-plans 或 subagent-driven-development 按任务卡执行。下列路径均相对项目根目录。

## 分发顺序

1. 先派 A 完成 A0，取得含未提交源码的共同基线 SHA、契约和样例。直接从当前 HEAD 建工作树会漏掉现有纠错组件。
2. 从共同基线分别启动 B、C、D、E。每个聊天复制下方公共提示词及对应任务卡，并附两份 Markdown 文档。若只有三个并行窗口，先开 B/C/D，首个空闲窗口接 E。
3. A 继续做后端装配与版本事务，D 可用样例做页面，E 可用合成数据开发评分。B、C 做真实模型测试时排队使用 GPU，各任务单独运行数据库、缓存和端口。
4. A 收回分支并集成，D 切真实服务，E 在冻结构建上测试。各任务报告提交、命令、结果以及跳过项。主分支发布按团队安排执行。

### 公共提示词

> 你是智溯医影的开发者。读 docs/superpowers/specs/2026-12-04-brain-segmentation-review-design.md 和本计划，只执行分给你的任务卡。使用 A 提供的共同基线和 contracts/brain-review/v1/ 样例。只修改本任务拥有的文件；共享契约和路由交给 A。使用独立工作树和临时数据，不改用户现有草稿、学习记录和数据库。模型、MRI、标签、密钥都不要提交。所有新流程只接受目标影像，支持传统方法和既有权重推理，排除训练、微调、atlas 和配准。目标参考标签仅供独立评分或明确登记的模拟专家选框，助手不能读取参考标签、Dice 或参考差异图。区分真实新推理、缓存和模拟。先写能暴露本任务问题的测试，再实现和验证。交接提供分支、提交、改动文件、运行命令、实际通过/失败/跳过、样例回执及限制。

## 共享契约 v1

A 在 contracts/brain-review/v1/ 固化字段、错误码、能力清单以及输入输出样例。下列接口是设计目标，ID 仅为示例。

| 操作 | 请求与返回 |
| --- | --- |
| 目标导入 | POST /api/admin/cases/import-target；multipart 包含 image 和 task_id。返回 case_id、geometry、允许的任务。 |
| 方法与推理 | GET /api/admin/methods?case_id=…&task_id=… 返回 method_id、family、available、reason、label_schema_id、prompt_requirements、editable_tools。POST /api/admin/segmentation/runs 接收 case_id、task_id、method_id、prompt、request_id。GET /api/admin/segmentation/runs/{run_id} 返回 queued/running/succeeded/failed、初稿 ID、coverage、几何和来源。 |
| 单框预览 | POST /api/admin/corrections/preview。例：{"case_id":"example","label_version_id":10,"expected_revision":3,"plane":"coronal","slice_index":96,"label_value":22,"box":[41,28,68,56],"intent":"remove","mode":"local"}。意图 add/remove/reshape，模式 local/vision。片号从 0 计，框为原始切面半开矩形。 |
| 区域与解释 | Preview 含 preview_id、base_revision、regions、views_used、citations、tool_receipts、run_mode。每个区域含 region_id、bbox、action、add_mask、remove_mask、conflict_mask、evidence_ids、reason、status。bbox 内每个 mask 逐行编码为 uint8 0/1 的 Base64，长度等于像素数；空差异编码为全零。 |
| 评分与保存 | 共用 EditSelection，含 preview_id、accepted_region_ids、manual_add、manual_remove、expected_revision。画笔补丁使用 bbox 和同一掩膜编码。服务端按“保存版 → 接受区域 → 画笔覆盖 → 保护别类”得到最终掩膜和摘要。现有 preview-dice 接口增加此输入，返回 before、after、delta、mask_digest 或不可评分原因。POST /api/admin/corrections/accept 传同一选择、request_id 及最近可用的 mask_digest；回读摘要须一致。 |
| 传播与错误 | 邻片仍走 preview，传 source_edit_id 和目标片号，只接受同病例、同类别已保存差异。每片单独接受。重复相同请求返回原回执；同 ID 内容不同或版本过期为 409，预览过期为 410，越界、未知标签或几何不匹配为 422。 |

### 开发中最容易漏的五个回归

旧草稿是否可恢复归 A；单片基线会不会把邻片记为空背景归 B；视觉服务失败后是否仍声称看过图归 C；缩放后框是否偏移、迟到的预览是否覆盖其他切片归 D；评分是否与真实保存掩膜一致归 E。A 在集成分支再交叉验证。

## 任务 A　集成人与接口负责人

> 你负责 A0 基线与契约、后端路由、版本事务和最后一次真实演示。独占 backend/app/main.py、schema.sql、db.py、store.py、contracts/brain-review/v1/、README.md 以及最终构建产物。其余模块由 B–E 各自提交。

- [ ] **A0 制作共同基线。** 盘点 HEAD、已改文件和新增源码。用筛选清单制作可检出的集成快照，保留原工作区；不可用 git add -A、clean 或 reset 清空改动。检查快照含 CorrectionStudio.tsx、cortex_review.py、preview_dice.py。使用 SQLite 一致性备份和配套掩膜文件，在副本验证旧草稿、完成版、学习记录能还原。
- [ ] **A0 发布契约。** 固化可用、无 GT、缺少权重、区域互斥、过期版本等样例，以及标签表和坐标。交付分支、SHA、样例路径和各任务的测试环境说明，此时放行 B/C/D/E。
- [ ] **A1 装配路由。** 在 backend/tests/test_review_api_contract.py 覆盖 API 权限、旧 atlas 入口、重试和并发冲突。把 B 的导入/推理、C 的预览接到新版路由；关闭旧上传路由、assistant/start 旧 engine 和工具注册中的配准触发路径，历史记录仍可读。
- [ ] **A2 统一提交。** 实现 compose_edit、accept 的同源规则。保护别类，空操作不写，接受前核对基准。掩膜、修订和幂等回执一致提交。若用外部文件，先临时写入并校验，处理重启遗留文件。完成后编辑派生草稿，回退产生可追踪记录。
- [ ] **A3 集成打包。** 合并 B、C，再接 D、E；统一构建 dist。记录带权重或取得权重的真实启动流程、硬件、失败处理和恢复步骤。以全新测试副本走一遍，再试从旧记录恢复。

**完成证据**　A0 提交 ID 和契约样例；A3 提交、后端全测、前端构建、标注 E2E、一次现场真实模型回放、回退前后掩膜摘要。

## 任务 B　真实分割方法与单影像输入

> 你负责方法注册、单目标影像导入和真实分割。拥有新模块 backend/app/method_registry.py、target_volume.py、segmentation_methods/、已有 backend/app/bi_jros.py 和 scripts/bi_jros_worker.py 的推理分支。向 A 提供 import_target、list_methods 和 run_method。

- [ ] 编写 backend/tests/test_method_registry.py，覆盖左右方位、原图几何、尺寸或模态异常、常量、非有限数据、缺权重与配准分支不可达。拆出可独立使用的目标影像校验。
- [ ] 实现局部传统方法。海马任务以当前切片的 ROI 和前景种子做灰度区域生长，仅在 ROI 内生成二值候选。以 coverage 标记仅本片输出，相邻片为未覆盖，同片可评分。供用户查看输出和参数。
- [ ] 查验已发布的 nnU-Net Task004 海马权重，核对版本、标签、适用裁剪与许可。独立运行时加载发布配置，恢复原图网格，保存原生亚区。海马并集只用于展示或同片比较，编辑选择原生类。[作者发布的权重](https://zenodo.org/records/3734294)
- [ ] 保留已验证输入上的 Bi-JROS 直接推理。用测试哨兵证明不会执行 transfer_atlas、Reg_Decoder 或训练分支。预检形状、模态、几何、设备和标签字典，不适配时返回可操作的原因。
- [ ] 对同一海马病例跑传统与全监督两条真实路径，记录耗时、来源、权重摘要、原生类别与覆盖。另在 OASIS 上生成一次可追溯初稿。权重或运行时不可用时报告未验收，不以模拟掩膜通过。

**完成证据**　根目录执行 .\.venv\Scripts\python.exe -m pytest backend/tests/test_method_registry.py -q；提交两个海马结果的相同切面对比和一次 OASIS 运行回执。

## 任务 C　多模态助手与知识复核

> 你负责让单助手对同一粗框给出有位置依据的修改。拥有 backend/app/review_agent/、config/review_knowledge/ 以及 assistant.py、cortex_review.py 的本次改动。向 A 提供 propose(context, images, knowledge, provider)，只返回提议。

- [ ] 在 backend/tests/test_review_agent.py 用合成 MRI、两个区域及冲突邻片测试一处建议、一处待确认。不向该服务注入 GT、评分器或整库访问。先生成受框、类别约束的候选分量，再让模型在其中选择；保留“维持原样”。
- [ ] 本地工具提取原图、当前轮廓、候选编号、ROI 放大、同病例邻片、局部灰度边缘和三维连通性。把支持和反证绑定到区域 ID，依据不足标明原因。对增、删、重画分别验证作用范围及别类保护。
- [ ] 知识条目记录 source_id、URL 或授权本地出处、章节、版本、核实的结构、模态与适用条件。按数据集与标签版本检索，先覆盖标签 22；海马缺少核实条目时允许空结果。将命中条目实际传入模型，拒绝未检索到的引用。
- [ ] 视觉输入先用合成图做连通性检查，再经允许用公开病例真实多图调用。验证结构化输出，只能引用给定 region_id。生成各区域的建议、具体理由、待确认位置和所有工具执行回执。拒绝外发、超时、无视觉能力、无资料、意见互相冲突均可复现，准确标示降级后的模式。
- [ ] 已接受的中心片差异只给相邻片提供位置和修改方向，邻片各自重新取图、生成独立候选。没有邻片或找不到对应边界时允许无建议。返回时带 source_edit_id。

**完成证据**　根目录执行 .\.venv\Scripts\python.exe -m pytest backend/tests/test_review_agent.py -q；交付第 97 片同框运行的视图清单、来源、逐区理由和真实模型回执。仅模拟响应不通过真实视觉验收。

## 任务 D　工作台与单框纠错

> 你拥有 frontend/src/。保留数据集浏览、学习参考库、切片缩略图和历史列表。根据 A 的样例开发，在真实联调后交付。E2E 测试文件由 E 管理。

- [ ] 改 Annotation.tsx、AnnotationEditor.tsx、AssistantSettings.tsx 和 lib/api.ts。开始页支持单份目标 MRI 或已有病例；同任务显示真实可用方法、依据及缺失条件。移除新建 atlas 上传入口，设置页只展示配置与连接状态。
- [ ] 改 CorrectionStudio.tsx、SliceViewer.tsx、AnnotationAssistant.tsx 和 SliceDicePreview.tsx。锁定病例、切面、标签和修订，用户说出意图或点选后只框一次。当前类高亮；新增、删除、冲突使用颜色加轮廓或符号。复用原框，看逐处建议、证据和邻片。
- [ ] 区域选择和画笔增删共享 EditSelection；比较时显示已保存 → 当前预览与初稿 → 当前版两种基准。无 GT、降级、过期时说明原因并保留框。迟到响应不能覆盖已切换的病例、片号或类别。
- [ ] 支持逐处接受或拒绝、保存并继续、邻片分别接受、重开上次切片和历史回退。在缩放、平移、窄屏时复测框的坐标，在切片跳转时复测黑屏和轮廓高亮。
- [ ] 从 fixtures 切到 B/C 的真实服务走同一流程。提交实际操作次数、前后截图、拒绝外发和错误状态。最终 dist 由 A 一次构建。

**完成证据**　frontend 目录执行 npm run build；提交一次真实前端回放，展示从导入到重开，以及一次选择性接受邻片。

## 任务 E　独立评分与回归

> 你拥有 backend/app/preview_dice.py、对应评分测试、scripts/evaluate_review_ablation.py、backend/tests/test_review_evaluation.py 和 e2e/tests/annotation.spec.ts。你的评分服务不向助手提供结果。真实数据验证使用副本。

- [ ] 从按方法 ID 评分改为检验病例、标签映射、切面、网格、覆盖与参考来源。测试无 GT、双空、部分覆盖、空间方向相反、其他类冲突、同片海马并集。将 EditSelection 的评分摘要与实际保存后的回读摘要比对。
- [ ] 冻结同一初稿、粗框、候选生成器与交互预算；分受试者设开发与留出集。用 96、97 片作已知例，再选建议至少 3 名独立受试者。区分普通框与参考答案模拟专家框，记录模型训练数据重叠未知等限制。
- [ ] 跑本地规则、影像候选、加入邻片、加入知识检索、加入视觉审阅，另做同一视觉条件下去掉检索的对照。固定留出病例前先确定目标与指标。既报每例 Dice 前后差值，也报有害建议率、达到同一质量的点击/笔画、耗时及未达目标数。人工效率测验隐藏即时 Dice，完成后解盲；模拟次数不代替用户耗时。
- [ ] E2E 覆盖同一海马病例切换方法、OASIS 97 片一次框选、部分接受、刷新与回退、只保存一张邻片、无 GT、视觉服务故障、版本 409。用已知小掩膜验证方向和越框保护。
- [ ] 记录真实/模拟、分母与跳过数，提交逐例表、命令和失败病例。验收是否实际调用影像与知识，和是否观察到额外收益，分别给结论。

**完成证据**　根目录执行 .\.venv\Scripts\python.exe -m pytest backend/tests/test_preview_dice.py backend/tests/test_review_evaluation.py -q；e2e 目录执行 npx playwright test -c annotation.config.ts。交付测量结果与重现步骤。

## 最终交付检查

- [ ] A 运行 .\.venv\Scripts\python.exe -m pytest backend/tests -q、前端构建及标注 E2E，记录通过、失败、跳过次数。
- [ ] 单 MRI → 同任务可选传统与全监督 → 初稿 → 单框 → 可定位建议与真实来源 → 单步差异 → 保存 → 重开。OASIS 标签 22 另有真实图像模型回放。
- [ ] 检查未接受的邻片与非目标标签摘要；拒绝外发时无图像网络请求；旧 atlas 结果可读，新入口无训练或配准调用。演示有 GT 与无 GT 两种模式。
- [ ] 附安装与启动步骤、权重与出处、演示数据要求、实际指标、失败清单和回退演练记录。模型待验证时明确列为未通过。

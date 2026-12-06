# 智溯医影多器官分割与智能纠错开发计划（第二版）

**目标**　从一份已登记任务的三维 CT 或 MRI 出发，用户可以选择适用方法生成真实初稿，框一次，让单助手根据影像和知识给出逐处可接受、可撤销的建议。

**架构与技术栈**　沿用 React、TypeScript、Vite、FastAPI、SQLite 和本地影像存储。推理、纠错提议、保存和独立评分分开。先读[软件设计书](../specs/2026-12-04-multiorgan-review-design-v2.md)。支持 Superpowers 的执行器可使用 executing-plans 或 subagent-driven-development 按任务卡执行。下列路径均相对项目根目录。

## 分发顺序

1. 先派 A 完成 A0，取得含未提交源码的共同基线 SHA、契约和样例。直接从当前 HEAD 建工作树会漏掉现有纠错组件。
2. 从共同基线分别启动 B、C、D、E。每个聊天复制下方公共提示词及对应任务卡，并附两份 Markdown 文档。若只有三个并行窗口，先开 B/C/D，首个空闲窗口接 E。
3. A 继续做后端装配与版本事务，D 可用样例做页面，E 可用合成数据开发评分。B、C 做真实模型测试时排队使用 GPU，各任务单独运行数据库、缓存和端口。
4. A 收回分支并集成，D 切真实服务，E 在冻结构建上测试。各任务报告提交、命令、结果以及跳过项。主分支发布按团队安排执行。

### 公共提示词

> 你是智溯医影的开发者。读 docs/superpowers/specs/2026-12-04-multiorgan-review-design-v2.md 和本计划，只执行分给你的任务卡。使用 A 提供的共同基线和 contracts/imaging-review/v2/ 样例。只修改本任务拥有的文件；共享契约和路由交给 A。使用独立工作树和临时数据，不改用户现有草稿、学习记录和数据库。权重、原始 CT/MRI、标签和密钥都不要提交。所有新流程只接受目标影像，覆盖脑、心、肺、腹及未来新增任务。原图尺寸可变，128³ 为可选模型块。传统与全监督由任务注册表接入。纠错须返回图割证据、先验开关差异和来源。排除训练、微调、atlas 和配准。目标参考标签仅供独立评分或明确登记的模拟专家选框，助手不能读取参考标签、Dice 或参考差异图。区分真实新推理、缓存和模拟。先写能暴露本任务问题的测试，再实现和验证。交接提供分支、提交、改动文件、运行命令、实际通过/失败/跳过、样例回执及限制。

## 共享契约 v2

A 在 contracts/imaging-review/v2/ 固化字段、错误码、能力清单以及输入输出样例。下列接口是设计目标，ID 仅为示例。

| 操作 | 请求与返回 |
| --- | --- |
| 目标导入 | POST /api/admin/cases/import-target；multipart 包含 image、task_id，按清单可附匹配的序列。返回 case_id、原生 shape、affine、spacing、方向、通道与可用任务；多类字典、有效标注范围、原生/派生映射和 exclusive/overlap 由 task_id 解析。 |
| 方法与推理 | GET /api/admin/methods?case_id=…&task_id=… 返回 method_id、family、available、reason、label_schema_id、modality、target_ids、空间预处理策略、coverage、prompt_requirements、editable_tools。POST /api/admin/segmentation/runs 接收 case_id、task_id、method_id、prompt、request_id。GET /api/admin/segmentation/runs/{run_id} 返回 queued/running/succeeded/failed、初稿 ID、coverage、几何和来源。 |
| 单框预览 | POST /api/admin/corrections/preview。例：{"case_id":"heart_example","task_id":"msd_task02_heart","label_version_id":10,"expected_revision":3,"plane":"coronal","slice_index":24,"label_value":1,"box":[41,28,68,56],"intent":"remove","mode":"local"}。意图 add/remove/reshape，模式 local/vision。片号从 0 计，框为原始切面半开矩形。 |
| 区域与解释 | Preview 含 preview_id、base_revision、regions、views_used、citations、tool_receipts、run_mode。每个区域含 region_id、bbox、action、add_mask、remove_mask、conflict_mask、evidence_ids、prior_ids、source_ids、能量分项、boundary_shift_mm、with_without_prior_changed、reason、status。bbox 内每个 mask 逐行编码为 uint8 0/1 的 Base64，长度等于像素数；空差异编码为全零。 |
| 评分与保存 | 共用 EditSelection，含 preview_id、accepted_region_ids、manual_add、manual_remove、expected_revision。画笔补丁使用 bbox 和同一掩膜编码。服务端按“保存版 → 接受区域 → 画笔覆盖 → 按 exclusive/overlap 执行标签保护”得到最终掩膜和摘要。现有 preview-dice 接口增加此输入，返回 before、after、delta、mask_digest 或不可评分原因。POST /api/admin/corrections/accept 传同一选择、request_id 及最近可用的 mask_digest；回读摘要须一致。 |
| 传播与错误 | 邻片仍走 preview，传 source_edit_id 和目标片号，只接受同病例、同类别已保存差异。每片单独接受。重复相同请求返回原回执；同 ID 内容不同或版本过期为 409，预览过期为 410，越界、未知标签或几何不匹配为 422。 |

### 开发中最容易漏的五个回归

旧草稿是否可恢复归 A；单片基线会不会把邻片记为空背景归 B；视觉服务失败后是否仍声称看过图归 C；缩放后框是否偏移、迟到的预览是否覆盖其他切片归 D；评分是否与真实保存掩膜一致归 E。A 在集成分支再交叉验证。

## 任务 A　集成人与接口负责人

> 你负责 A0 基线与契约、后端路由、版本事务和最后一次真实演示。独占 backend/app/main.py、schema.sql、db.py、store.py、contracts/imaging-review/v2/、README.md 以及最终构建产物。其余模块由 B–E 各自提交。

- [ ] **A0 制作共同基线。** 盘点 HEAD、已改文件和新增源码。用筛选清单制作可检出的集成快照，保留原工作区；不可用 git add -A、clean 或 reset 清空改动。检查快照含 CorrectionStudio.tsx、cortex_review.py、preview_dice.py。使用 SQLite 一致性备份和配套掩膜文件，在副本验证旧草稿、完成版、学习记录能还原。
- [ ] **A0 发布契约。** 固化非立方 CT/MRI、标签 ID 跨任务重名、互斥类图、可重叠通道、左右肾派生并集、未标注类别和候选证据样例。约定变换链、mm、覆盖掩膜与原编号类型。发布 SHA、样例及测试环境，放行 B/C/D/E。
- [ ] **A1 装配路由。** 在 backend/tests/test_review_api_contract.py 覆盖 API 权限、旧 atlas 入口、重试和并发冲突。把 B 的导入/推理、C 的预览接到新版路由；关闭旧上传路由、assistant/start 旧 engine 和工具注册中的配准触发路径，历史记录仍可读。
- [ ] **A2 统一提交。** 实现 compose_edit 与 accept，共用预览最终选择。互斥协议锁定其他类；可重叠协议仅改目标通道。空操作不写，按版本检查。掩膜、修订和幂等回执同步提交；外部文件先校验，处理中断，完成版可派生草稿并回退。
- [ ] **A3 集成打包。** 合并 B、C，再接 D、E；统一构建 dist。记录带权重或取得权重的真实启动流程、硬件、失败处理和恢复步骤。以全新测试副本走一遍，再试从旧记录恢复。

**完成证据**　A0 提交 ID 和契约样例；A3 提交、后端全测、前端构建、标注 E2E、一次现场真实模型回放、回退前后掩膜摘要。

## 任务 B　真实分割方法与单影像输入

> 你负责跨部位数据接入、模型目录和真实分割。拥有 config/datasets/、新模块 method_registry.py、target_volume.py、segmentation_methods/ 及已有 bi_jros.py、bi_jros_worker.py 的直接推理分支。提供 import_target、list_methods、run_method。

- [ ] 以 OASIS、MSD 左心房 MRI、MSD 肺肿瘤 CT、AMOS 腹部 CT/MRI 编写数据配置，校验原始标签、模态、方向、未知区域、许可和主体拆分。用 Task04 海马亚区及 AMOS 左右肾的派生并集补测。新任务仅注册配置及适用方法，浏览器不按部位写分支。
- [ ] 实现跨任务传统基线，使用框内区域生长或带前背景种子的图割。单类输出二值掩膜，多类分别计算并按协议处理冲突。保存种子、参数、数据覆盖与用时。不能把未运行的邻片或未标类别填成背景参与评分。
- [ ] 全监督适配器加载匹配的冻结权重。首先核对 MSD Task002_Heart、Task006_Lung；腹部多器官在 AMOS 上核对已发布模型的 CT/MRI 模态、标签交集、序列与缺类。优先验证一个覆盖多器官的 CT 权重与至少一个 MRI 权重。仅相同语义评分，缺权重写明原因。[MSD 任务权重](https://zenodo.org/records/3734294) [腹部 CT 预训练候选](https://github.com/ljwztc/CLIP-Driven-Universal-Model)
- [ ] 按模型记录原生和网络几何、轴顺序、spacing、裁剪框、padding、块尺寸、滑窗融合和逆向映射。只在已验证的模型内使用 128³。连续值与离散标签分别插值。为非立方、厚层、翻转、斜向 affine、小灶及标注值大于 255 写测试；保留 Bi-JROS 已验证尺寸，断言直接推理不执行配准或训练。
- [ ] 在四部位分别选择真实病例走传统方法；在同一左心房 MRI 及肺肿瘤 CT 各对比匹配的传统和监督结果，在腹部记录多器官监督输出及缺类。CT/MRI 分行列样本、校验值、空间往返、耗时、覆盖和状态。本地现有 OASIS 初稿仍须可重放。

**完成证据**　根目录运行 .\.venv\Scripts\python.exe -m pytest backend/tests/test_method_registry.py -q。交付数据与权重清单、四部位实际结果表以及原图标记点往返测试。

## 任务 C　多模态助手与知识复核

> 你负责让单助手对同一粗框给出有位置依据的修改。拥有 backend/app/review_agent/、config/review_knowledge/ 以及 assistant.py、cortex_review.py 的本次改动。向 A 提供 propose(context, images, knowledge, provider)，只返回提议。

- [ ] 在 backend/tests/test_review_agent.py 用合成 CT 和 MRI 验证单框三种意图。冻结框外与受保护像素，加入“保持原样”。预览服务不注入 GT、评分器或整库连接。
- [ ] 提供 solve_roi(image, mask, intent, task_priors, seeds, spacing)。参考 Boykov–Jolly 构造外观单点代价与梯度邻接代价，借鉴 Delong–Boykov 加入已核实关系。记 E = 外观项 + 边界项 + 改动项 + 可用先验项，权重按任务在开发数据冻结。硬约束只用于可信种子、框外、协议互斥与用户锁定。缺少父结构、无法表达的关系返回不适用或标记待复核。[关系图割论文](https://cs.uwaterloo.ca/~yboykov/Abstracts/iccv09-abs.html)
- [ ] 分操作生成候选。补标只扩张目标；去多标只在当前目标内部收缩；修边锁定毫米窄带以外像素并允许双向位移。区域可包含新增与删除两张差异图。报告新增/移除体素、边缘代价差、邻片支持、触发的先验、对应位置和反证。按同一 ROI 重跑关闭先验的版本，记录是否改变候选。
- [ ] 建立按 modality、target、协议版本检索的知识条目，含来源章节、适用前提、硬/软属性、所需观测与缺失处理。心、肺、腹均需真实可追溯条目；FreeSurfer 资料限经核实的脑任务。模型凭 region_id 与实际回执解释候选。检查拒绝外发、超时、假引用、证据矛盾。可选 CT 实验仅用冻结语义模型的匹配输出作软证据，记录概率来源与初稿的依赖关系。
- [ ] 已接受的中心片差异只给相邻片提供位置和修改方向，邻片各自重新取图、生成独立候选。没有邻片或找不到对应边界时允许无建议。返回时带 source_edit_id。

**完成证据**　根目录运行 .\.venv\Scripts\python.exe -m pytest backend/tests/test_review_agent.py -q。提交一例非脑 MRI 和一例 CT 的真实逐区记录，三个意图各交支持、冲突或放弃的用例，至少一条真实视觉调用。

## 任务 D　工作台与单框纠错

> 你拥有 frontend/src/。保留数据集浏览、学习参考库、切片缩略图和历史列表。根据 A 的样例开发，在真实联调后交付。E2E 测试文件由 E 管理。

- [ ] 修改 Annotation.tsx、AnnotationEditor.tsx、AssistantSettings.tsx 和 lib/api.ts。开始页选择或导入 CT/MRI，再按任务和协议列适用方法、模态、原生类别和覆盖范围。移除 atlas 新建入口；设置页保持配置职责。
- [ ] 改 CorrectionStudio.tsx、SliceViewer.tsx、AnnotationAssistant.tsx 和 SliceDicePreview.tsx。锁定病例、切面、标签和修订，用户说出意图或点选后只框一次。当前类高亮；新增、删除、冲突使用颜色加轮廓或符号。复用原框，看逐处建议、证据和邻片。
- [ ] 区域选择和画笔增删共享 EditSelection；比较时显示已保存 → 当前预览与初稿 → 当前版两种基准。无 GT、降级、过期时说明原因并保留框。迟到响应不能覆盖已切换的病例、片号或类别。
- [ ] 支持逐处接受或拒绝、保存并继续、邻片分别接受、重开上次切片和历史回退。在缩放、平移、窄屏时复测框的坐标，在切片跳转时复测黑屏和轮廓高亮。
- [ ] 从 fixtures 切到 B/C 的真实服务走同一流程。提交实际操作次数、前后截图、拒绝外发和错误状态。最终 dist 由 A 一次构建。

**完成证据**　frontend 目录执行 npm run build；提交一次真实前端回放，展示从导入到重开，以及一次选择性接受邻片。

## 任务 E　独立评分与回归

> 你拥有 backend/app/preview_dice.py、对应评分测试、scripts/evaluate_review_ablation.py、backend/tests/test_review_evaluation.py 和 e2e/tests/annotation.spec.ts。你的评分服务不向助手提供结果。真实数据验证使用副本。

- [ ] 按目标、网格、覆盖、标签语义和参考来源决定可否评分。测试单边或双空、部分覆盖、左右翻转、互斥与允许重叠的类别、只读原生并集及可编辑的派生任务。将 EditSelection 的评价摘要与保存后读回的掩膜摘要比对。
- [ ] 96、97 片仅作脑部回归。对脑、心、肺、腹建清单，按受试者拆分开发与测试，同一病例或重复时相归同组。主体映射未知则标记局限；建议按任务追加至少 3 名留出受试者初测。固定相同初稿、框、种子和交互预算。
- [ ] 配对比较保持原样、仅影像图割、同框加入空间先验、加检索、加真实视觉审阅；在视觉条件相同下关闭先验重测。冻结候选生成/模型参数，改变先验的实验允许产生不同候选，排序实验则固定候选。分动作报告增删的 FP、FN、Dice 与有害建议率；修边另列物理边界误差（如 HD95，mm）。人工效率试验隐藏即时得分，模拟框和用时另列。
- [ ] E2E 覆盖单器官单类、单器官多类、多器官多类、多器官合并单类与合法重叠通道。用非立方厚层 CT 测小灶、用 MRI 测改边、用 AMOS 测其他器官保护。再测部分接受、刷新、回退、无 GT、离线、过期与 409。
- [ ] 记录真实/模拟、分母与跳过数，提交逐例表、命令和失败病例。验收是否实际调用影像与知识，和是否观察到额外收益，分别给结论。

**完成证据**　根目录执行 .\.venv\Scripts\python.exe -m pytest backend/tests/test_preview_dice.py backend/tests/test_review_evaluation.py -q；e2e 目录执行 npx playwright test -c annotation.config.ts。交付测量结果与重现步骤。

## 最终交付检查

- [ ] A 运行 .\.venv\Scripts\python.exe -m pytest backend/tests -q、前端构建及标注 E2E，记录通过、失败、跳过次数。
- [ ] 四部位真实数据回放；左心房 MRI 与肺部 CT 在同一病例各能选择传统和匹配的全监督权重；腹部显示多类真输出。任一格未验收就列明。单框 → 真实证据与先验开关对照 → 单步差异 → 保存、重开及回退。
- [ ] 检查未接受的邻片与非目标标签摘要；拒绝外发时无图像网络请求；旧 atlas 结果可读，新入口无训练或配准调用。演示有 GT 与无 GT 两种模式。
- [ ] 附安装与启动步骤、权重与出处、演示数据要求、实际指标、失败清单和回退演练记录。模型待验证时明确列为未通过。

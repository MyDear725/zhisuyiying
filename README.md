# 智溯医影

智溯医影是一个在本机运行的 CT 与 MRI 标注工作台。可以导入一份三维 NIfTI，选择任务和初稿方法，在原图框住一处疑问，再逐个决定是否接受助手的修改。日常标注只需要目标影像。参考分割由独立评分模块使用。

[三分钟演示与实测结果](docs/validation/multiorgan-demo.md)

![左心房 MRI 的单框纠错和逐区复核](docs/screenshots/33_multiorgan_cardiac_review.png)

## 从哪里开始

Windows 上解压源码包，在项目目录运行以下命令。包内已有前端构建产物，需要 Python 3.11 或 3.12。首次安装 Python 依赖需要网络。

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -ImagingOnly -Port 8076
```

打开 [标注工作台](http://127.0.0.1:8076/annotation)。选任务，再选已有病例或上传与任务匹配的单序列 `.nii` / `.nii.gz`。项目原有的海马学习题库可用 `start.ps1 -Archive D:\data\Task04_Hippocampus.tar` 初始化。数据库、NIfTI、模型权重和服务密钥都存放在使用者自己的机器上。

1. **生成初稿**。选择可用方法。区域生长在所选切片拖框，可以再点一个确定属于目标的像素。整卷模型按对应发布权重的输入要求运行。
2. **框一次复核**。选修正类别和「补漏标」「去多标」或「修边界」，在原图拖框。逐区检查增删像素、支持和反对依据。可以复用原框换操作、只接受一部分、用画笔微调或全部保留。
3. **核对并保存**。有同网格、同标签定义的参考时显示本片本类的保存前后 Dice；缺少参考时仍可保存。只推理一个框的版本按已声明范围计分。初稿和各次保存均可复查。
4. **继续或导出**。可将本片已保存的改动作为相邻切片的定位提示，每片重新计算、单独确认。完成后从「我的标注」重开派生版本或导出。下载 ZIP 含原始轴向排列和空间坐标的 NIfTI、类别映射、覆盖范围和修订记录。

## 任务与方法

| 选哪个任务 | 可选初稿及适用范围 |
| --- | --- |
| OASIS 衍生脑 MRI | 区域生长；匹配本机已验证 OASIS 网格时可选 Bi-JROS 的直接分割分支。保留本地类号，结构名以本地数据字典的核实结果为准。 |
| MSD 海马 MRI | 区域生长；配置对应 nnU-Net 权重后可分前、后海马。 |
| MSD 心脏 MRI | 左心房区域生长或 Task002 Heart 的冻结 nnU-Net。 |
| MSD 肺部 CT | 原发肺肿瘤区域生长或 Task006 Lung 的冻结 nnU-Net。 |
| AMOS 腹部 CT、MRI | 15 个原生前景类和派生双肾任务。TotalSegmentator 使用对应模态标签映射，原生复合标签 15 未纳入该模型的目标。 |

病例保持原始体素尺寸、间距和方向记录，显示前只统一轴顺序。各方法自行处理网络输入并映回原图。新增任务在 [数据任务清单](config/datasets/review_tasks/catalog.json) 登记模态、协议、类别和适用方法。任务被列出与本机已具备可运行权重分别显示。

## 助手怎样决定改哪里

本地算法对框内前景和背景的影像外观、边缘和已知邻片轮廓打分，求解局部图割。补漏标只提出新增，去多标只提出删除，修边界允许窄带内双向修改。互斥协议保护其他类别，允许重叠的协议使用独立二值通道。按任务、模态、类别、意图检索带来源的条目，并记录可执行的软约束是否改变候选。心脏的距离惩罚、肺部对邻片缺失的处理属于工程假设。逐区数字和来源可在页面展开。

可选视觉复核将用户此次允许发送的局部视图、候选标号与证据提交至兼容视觉服务。服务须返回可核对的图像挑战和合法区域引用。失败时显示原因并继续使用本地结果。在项目根目录的 `.env` 配置 `ZSYY_VISION_BASE_URL`、`ZSYY_VISION_MODEL` 和 `ZSYY_VISION_API_KEY`。视觉端点和密钥可沿用已设的 `ZSYY_AGENT_*` 对应值，模型须支持图像输入。本机以 `qwen3-vl-plus` 在合成视图上完成过真实调用。

## 模型安装与验证

区域生长和本地纠错使用后端依赖。MSD 的整卷推理可调用已冻结的 nnU-Net v2 权重，通过 `ZSYY_NNUNETV2_PYTHON` 和 `ZSYY_NNUNETV2_WEIGHTS` 指定解释器与权重根目录。TotalSegmentator 使用 `ZSYY_TOTALSEG_PYTHON` 和 `ZSYY_TOTALSEG_WEIGHTS`。三项 MSD 发布模型的固定版本、下载命令、SHA256 核验和兼容的 v1 目录见[模型部署手册](config/datasets/review_tasks/README.md)。[配置示例](.env.example)

评分时可将已核实的参考标签置于 `data/evaluation/<task_id>/<case_id>.nii.gz`。独立重叠通道使用 `data/evaluation/<task_id>/<case_id>/<标签值>.nii.gz`。既有配对数据也可作评分参考。若双方均为空则 Dice 无定义，前端可显示缺值；评分数据不进入候选生成和外部视觉请求。模型可用性、实图的覆盖范围、已知局限应分别核对。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
cd frontend
npm.cmd ci
npm.cmd run build
```

[软件设计书](docs/superpowers/specs/2026-12-04-multiorgan-review-design-v2.md) · [开发计划](docs/superpowers/plans/2026-12-04-multiorgan-delivery-v2.md) · [接口契约](contracts/imaging-review/v2/README.md) · [真实病例纠错评估](docs/validation/review-ablation-v2.md) · [数据来源与许可](docs/07_数据来源引用与许可.md)

## 历史标注和学习界面

「我的标注」还提供旧版本记录入口。原有数据集浏览、学习参考库和海马练习保留。下列截图展示已有工作区及学习资源。

![既有 OASIS 标注工作区](docs/screenshots/30_oasis_annotation_workspace.png)

![学习参考库](docs/screenshots/31_reference_library.png)

![人体部位导航](docs/screenshots/32_dataset_atlas.png)

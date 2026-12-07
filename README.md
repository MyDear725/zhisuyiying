# 智溯医影

**智溯医影是面向医学影像教学与科研的本地三维标注工作台。** 打开一份脑、心脏、肺部或腹部的 CT / MRI 后，标注者可以从空白逐片勾画，也可以选择与任务匹配的方法，一键生成整例初稿。例如，同一份 OASIS 脑 MRI 可以分别用 Bi-JROS 和 BRBS 生成两个版本，在同一切片上比较边界，再决定从哪一版开始修改。

在编辑器里，画布标明当前切片和类别。边界明确时，可以用画笔、橡皮或闭合轮廓直接修改。想让助手参与时，选择「补漏标」「去多标」或「修边界」，框住疑问区域。本地助手根据当前影像灰度、已有轮廓和可用的邻片信息，用图割提出修改建议，由标注者逐处决定是否接受。有配对参考标签时，还可以在保存前查看本片、本类的 Dice 变化。每次保存都可追溯，完成后可导出原始空间中的 NIfTI 标注。

![OASIS 脑 MRI 冠状面第 97 片，当前类别 22 的轮廓、手绘工具和助手复核入口](docs/screenshots/34_multiorgan_annotation_workspace.png)

[三分钟多器官演示](docs/validation/multiorgan-demo.md) · [第 97 片的修改记录与局部 Dice 对照](docs/validation/manual-and-bijros.md) · [左心房 MRI 复核示例](docs/screenshots/33_multiorgan_cardiac_review.png)

## 从哪里开始

Windows 上解压源码包，在项目目录运行以下命令。包内已有前端构建产物，需要 Python 3.11 或 3.12。首次安装 Python 依赖需要网络。

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -ImagingOnly -Port 8076
```

打开 [标注工作台](http://127.0.0.1:8076/annotation)。选任务，再选已有病例或上传与任务匹配的单序列 `.nii` / `.nii.gz`。项目原有的海马学习题库可用 `start.ps1 -Archive D:\data\Task04_Hippocampus.tar` 初始化。数据库、NIfTI、模型权重和服务密钥都存放在使用者自己的机器上。

1. **选择起点**。点「从空白手动勾画」可直接打开空稿，无需模型或提示框。想要自动初稿，就在同一页选分割方法，点「一键分割整例」。每个方法列出实际覆盖的类别，成功后自动打开新版本。
2. **勾画或请求复核**。选当前类别，用「画笔」补画、「橡皮」擦除，或沿边缘拖动「闭合轮廓」，松手填充后点「保存本片」。希望助手提出候选时，选择「补漏标」「去多标」或「修边界」并拖框。可逐区检查增删像素，只接受一部分或放弃建议。
3. **核对并保存**。有同网格、同标签定义的参考时显示本片本类的保存前后 Dice；缺少参考时仍可保存。只推理一个框的版本按已声明范围计分。初稿和各次保存均可复查。
4. **继续或导出**。可将本片已保存的改动作为相邻切片的定位提示，每片重新计算、单独确认。完成后从「我的标注」重开派生版本或导出。下载 ZIP 含原始轴向排列和空间坐标的 NIfTI、类别映射、覆盖范围和修订记录。

## 任务与方法

| 选哪个任务 | 可选初稿及适用范围 |
| --- | --- |
| OASIS 衍生脑 MRI | BRBS 或 Bi-JROS。两者分别调用各自训练好的分割分支，直接为整例生成本地 13 个前景类别。Bi-JROS 提供原始输出和「原图网格判类」两种选项。OASIS 专用 nnU-Net v2 需要匹配这套标签的权重和发布清单。 |
| MSD 海马 MRI | nnU-Net v2 海马模型，区分前、后海马。 |
| MSD 心脏 MRI | nnU-Net v2 左心房模型。 |
| MSD 肺部 CT | nnU-Net v2 原发肺肿瘤模型。 |
| 胸部 CT · 双肺轮廓 | 传统 HU 阈值与三维连通域，或 TotalSegmentator 的五肺叶合并。两者均覆盖整例，可复用已导入的 MSD 胸部 CT。该任务评分需要单独的双肺参考标签。 |
| AMOS 腹部 CT、MRI | TotalSegmentator 输出与 AMOS 对齐的 14 类器官，也支持派生双肾任务。CT 还可选 MONAI 3D U-Net，专门生成整卷的脾脏轮廓。 |

病例保持原始体素尺寸、间距和方向记录，显示前只统一轴顺序。各方法自行处理网络输入并映回原图。新增任务在 [数据任务清单](config/datasets/review_tasks/catalog.json) 登记模态、协议、类别和适用方法。任务被列出与本机已具备可运行权重分别显示。

## 助手怎样决定改哪里

本地算法对框内前景和背景的影像外观、边缘和已知邻片轮廓打分，求解局部图割。补漏标只提出新增，去多标只提出删除，修边界允许窄带内双向修改。互斥协议保护其他类别，允许重叠的协议使用独立二值通道。按任务、模态、类别、意图检索带来源的条目，并记录可执行的软约束是否改变候选。心脏的距离惩罚、肺部对邻片缺失的处理属于工程假设。逐区数字和来源可在页面展开。

手绘路径直接保存用户的笔迹。编辑器列出初稿方法和当前预览的助手执行状态。对没有整卷预测的手绘空稿，评分范围按该类别实际标记过的像素计算，未画切片可继续打开。[第 97 片逐步核对与 13 例初稿比较](docs/validation/manual-and-bijros.md)

可选视觉复核将用户此次允许发送的局部视图、候选标号与证据提交至兼容视觉服务。服务须返回可核对的图像挑战和合法区域引用。失败时显示原因并继续使用本地结果。在项目根目录的 `.env` 配置 `ZSYY_VISION_BASE_URL`、`ZSYY_VISION_MODEL` 和 `ZSYY_VISION_API_KEY`。视觉端点和密钥可沿用已设的 `ZSYY_AGENT_*` 对应值，模型须支持图像输入。本机以 `qwen3-vl-plus` 在合成视图上完成过真实调用。

## 模型安装与验证

传统肺野分割和本地纠错使用后端依赖，其余整卷方法需要与任务匹配的权重和推理环境。MSD 使用 `ZSYY_NNUNETV2_PYTHON` 和 `ZSYY_NNUNETV2_WEIGHTS`，TotalSegmentator 使用 `ZSYY_TOTALSEG_PYTHON` 和 `ZSYY_TOTALSEG_WEIGHTS`。MONAI 脾脏模型使用 `ZSYY_MONAI_PYTHON` 和 `ZSYY_MONAI_SPLEEN_WEIGHTS`。BRBS 使用 `ZSYY_BRBS_SOURCE` 和 `ZSYY_BRBS_CHECKPOINT`，解释器可沿用 `ZSYY_MODEL_PYTHON`。模型不可用时，页面展示原因。[部署手册](config/datasets/review_tasks/README.md) · [配置示例](.env.example)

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

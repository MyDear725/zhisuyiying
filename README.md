# 智溯医影

**智溯医影是面向医学影像教学与科研的本地三维标注工作台。** 打开一份脑、心脏、肺部或腹部的 CT / MRI 后，标注者可以从空白逐片勾画，也可以选择与任务匹配的方法，一键生成整例初稿。例如，同一份 OASIS 脑 MRI 可以分别用 Bi-JROS 和 BRBS 生成两个版本，在同一切片上比较边界，再决定从哪一版开始修改。

在编辑器里，画布标明当前切片和类别。边界明确时，可以用画笔、橡皮或闭合轮廓直接修改。想让助手参与时，选择「补漏标」「去多标」或「修边界」，框住疑问区域。本地助手根据当前影像灰度、已有轮廓和可用的邻片信息，用图割提出修改建议，由标注者逐处决定是否接受。有配对参考标签时，还可以在保存前查看本片、本类的 Dice 变化。每次保存都可追溯，完成后可导出原始空间中的 NIfTI 标注。

![OASIS 脑 MRI 冠状面第 97 片，当前类别 22 的轮廓、手绘工具和助手复核入口](docs/screenshots/34_multiorgan_annotation_workspace.png)

[三分钟多器官演示](docs/validation/multiorgan-demo.md) · [第 97 片的修改记录与局部 Dice 对照](docs/validation/manual-and-bijros.md) · [左心房 MRI 复核示例](docs/screenshots/33_multiorgan_cardiac_review.png)

## 从哪里开始

在 Windows 上安装 Python 3.11 或 3.12，然后克隆并启动。仓库包含已构建的前端，首次安装后端依赖需要联网。

```powershell
git clone https://github.com/MyDear725/zhisuyiying.git
cd zhisuyiying
powershell -ExecutionPolicy Bypass -File .\start.ps1 -ImagingOnly -Port 8076
```

打开 [标注工作台](http://127.0.0.1:8076/annotation)。新安装从空病例库开始，选任务后导入匹配的单序列 `.nii` / `.nii.gz` 即可创建手绘草稿。自动分割需要相应方法与权重。Linux / macOS 可在仓库根目录运行 `ZSYY_IMAGING_ONLY=1 ZSYY_PORT=8076 bash start.sh`。数据库、病例、服务密钥和权重保存在运行后端的主机上。

### 保存和切换模型连接

打开「助手与模型」，点击「大模型助手」，填写备注名称、服务地址、模型名及服务需要的 API Key。历史表格支持测试连接、使用、停用、编辑和删除；不显示额度、IP 或时间字段。刷新或重启后仍保留配置与选择。

启用的连接同时供历史编辑器的文字工具助手和新版工作台的视觉复核使用。视觉复核需要支持图像输入的模型。点击发送按钮，或选择外部视觉复核后执行框选操作，即发起相应请求，无需额外勾选。测试连接只测试文字接口，不代表视觉或工具调用能力已验证。没有启用历史连接时，视觉服务可继续使用下面的环境变量配置；内置操作指引仍可离线使用。

配置和密钥保存在本机 `data/app.db`，密钥不会回传到历史列表或写入浏览器存储。该数据库含本机凭据，不应打包分享。编辑时密钥留空表示保留，勾选清除可移除已保存密钥。

### 给标注助手接入千问视觉 API

将根目录的 `.env.example` 复制为 `.env`，填写以下三项并重启后端。Base URL 取自密钥所属地域和业务空间。下例使用北京地域，在自己的业务空间开通相应模型。[百炼视觉 API 配置](https://help.aliyun.com/zh/model-studio/qwen-vl-compatible-with-openai)

```dotenv
ZSYY_VISION_BASE_URL=https://YOUR_WORKSPACE_ID.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
ZSYY_VISION_MODEL=qwen3-vl-plus
ZSYY_VISION_API_KEY=替换为自己的服务密钥
```

在单框纠错页输入问题，直接点「发送给视觉模型 API」。浏览器把请求发到同源的 `POST /api/admin/corrections/ask`。后端使用密钥将原话、当前整片及已保存的目标轮廓、框内视图和可用的相邻切片局部图发送给视觉服务。成功后页面显示模型原话，「本次调用回执」可查看视图数量和服务商返回的请求编号。

例如，框住一个独立错标后输入「把这一整块去掉」。助手可以调用本地工具找出框内属于当前标签的完整连通区域。唯一匹配时立即预览删除，多块匹配时可逐块选择。配对参考可用于比较本片本类 Dice，点击「确认并保存移除」后才写入标注版本。

### 让同一局域网的队友使用

在保存病例和密钥的主机上，用 `ipconfig` 查看 Wi-Fi 或以太网的 IPv4 地址。假设地址是 `192.168.1.20`，用下面的命令启动，实际使用时替换成这台主机的地址。

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -ImagingOnly -HostAddr 192.168.1.20 -Port 8076
```

队友在同一网络的浏览器打开 `http://192.168.1.20:8076/annotation`，即可共享这台主机上的病例和模型配置。若浏览器连不上，检查主机防火墙在专用网络上是否允许来自本地子网的 TCP 8076 连接。当前教师角色用于可信局域网演示，公网部署需要身份认证和 HTTPS。

### 标注流程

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

「发送给视觉模型 API」可在还没有候选区域时直接提问。「外部视觉复核」用于检查已有候选，按区域返回支持、反对或不确定的理由。服务须正确读出图像校验码。接口失败时，页面显示失败原因，用户可以继续使用本地工具。

### 模型建议怎样执行

视觉模型同时返回文字建议和结构化修改指令：操作类型、原图像素范围、指定标注块或候选编号，以及边界调整的方向和 1–3 像素幅度。后端验证指令并直接生成预览，前端不再根据关键词重判操作，也不会将局部擦除自动扩大为整块删除。

加宽和收窄按明确的像素幅度执行；整块删除只选择模型指定且完整位于选框内的标注块；应用候选使用已有候选的精确掩膜。需要沿影像边界补、删或修边时，图割只在模型指定的小范围内生成候选，其轮廓仍需人工复核。超范围、未知编号、相互矛盾或缺少定位的指令不会换一种操作继续执行。

页面显示操作范围和实际增删像素，确认后才保存，并将模型指令和保存计数记录到修订历史。等待模型期间若修订发生变化，旧建议会被拒绝。当前支持当前切片、当前类别的单步预览；复杂或多步骤指令需要拆分，不保证模型建议在解剖上正确。

已验证：完整后端测试 180 项通过、4 项因本机条件跳过；使用千问 `qwen3-vl-plus` 对合成图进行真实请求，“C1 右侧收窄一像素”准确删除 30 个边缘像素，“删除 C2”准确删除该块的 180 个像素，均保留其他块。以上验证针对指令执行一致性，不等于临床或医学分割准确率验证。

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

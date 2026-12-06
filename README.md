<div align="center">

# 智溯医影

### 从影像浏览到辅助勾画，再到人工复核与导出

医学影像智能标注工作台 · 单助手引导 · OASIS / 海马 MRI

**对话驱动工具 · MedSAM 框选分割 · 切片管理 · 可追溯标注**

<sub>React 18 / TypeScript / FastAPI / SQLite / 可选独立 PyTorch 推理环境</sub>

[界面预览](#界面预览) · [核心功能](#核心功能) · [快速开始](#快速开始) · [模型与助手配置](#模型与助手配置) · [开发与验证](#开发与验证) · [项目文档](#项目文档)

</div>

## 关于项目

智溯医影将医学影像浏览、模型辅助勾画、人工修正和结果导出串联在一个工作台中。当前版本以 **OASIS 全脑 MRI 与 MSD 海马 MRI** 为演示对象，面向医学影像标注与教学场景，保留原有参考学习、练习和历史记录功能。

打开首页即可进入标注工作区，选择病例和切片后开始。用户无需手动切换教师角色，也不需要逐个点击执行计划：在影像上拖出目标框，松手后调用本机 MedSAM，生成轮廓，由用户决定保存或丢弃；检查、修正后再确认完成。

**当前提供可直接演示的本地单助手闭环，以及可配置的单步大模型工具调用。** 本地助手根据当前步骤选择和执行工具；大模型接口支持 tools，工具实际结果回传后生成下一步提示。最终确认必须由用户点击，助手不自动批准标注。Bi-JROS 已作为 **OASIS 实验性整例分割工具** 接入：使用官方现有权重的编码器与分割解码器，保留原始多类预测。另有单样例入口，通过同一权重的配准分支迁移用户上传的标签，两条路径均使用已有权重推理。

在「按参考样例分割」中上传一例脑 MRI 和配套标签，助手使用 Bi-JROS 生成目标病例的初稿。选择类别与「少画了一块」或「多画了一块」，点一下错误的位置，默认由 MultiverSeg 结合该例参考切片和当前轮廓生成局部预览。绿色显示新增，红色显示移除，点击「接受并保存本片修改」才写入草稿。去多标时可以展开「比较另一种去多标建议」试用 nnInteractive。库内 OASIS 目标使用已核对的本地图谱时，可对照本地 Testseg 查看当前类别的逐片 Dice。

点选模型在本机运行。MultiverSeg 使用项目配置的 GPU Python，源码目录下需要官方 v1 权重、`deps/UniverSeg` 和依赖。nnInteractive 使用独立 Python 环境，本版实测 `nnInteractive==1.1.3`、`nnunetv2==2.6.2` 和 v1.0 权重。路径设置见 [.env.example](.env.example)。[MultiverSeg 源码与权重](https://github.com/halleewong/MultiverSeg) · [nnInteractive 官方权重与许可](https://huggingface.co/MIC-DKFZ/nnInteractive)

演示步骤与当前边界见 [12月初演示说明](docs/13_逐类修正与单助手演示说明.txt)。

## 界面预览

### OASIS 全脑影像标注工作台

![OASIS 全脑影像标注工作台：切片浏览、轮廓编辑与数据集参考对照](docs/screenshots/30_oasis_annotation_workspace.png)

在同一工作台中浏览 OASIS 切片、使用 AI 框选辅助勾画，并通过画笔、橡皮和参考轮廓对照修正标注。截图展示的是轮廓叠加与参考对照界面，不作为模型精度评测结果。

### 学习参考库

![学习参考库：参考病例卡片、部位筛选与病例缩略图](docs/screenshots/31_reference_library.png)

通过轮换病例卡片、部位筛选和病例编号检索浏览参考影像，进入病例查看切片与参考轮廓。

### 球面数据集浏览

![人体部位导航：球面数据集浏览与接入状态展示](docs/screenshots/32_dataset_atlas.png)

拖动球面浏览不同部位的数据集，点击图块聚焦；已接入的数据集可进入标注，未接入的数据集展示接入说明。

<details>
<summary>历史界面与旧版学习模块截图</summary>

以下保留原版设计示例。当前首页直接进入标注工作区，旧欢迎页不再是默认入口。

<table>
  <tr>
    <th width="50%">沉浸式欢迎页</th>
    <th width="50%">轻量绘制工具区</th>
  </tr>
  <tr>
    <td><img src="docs/screenshots/28_welcome_current.jpg" alt="深色全屏旋转影像欢迎页与镜面工作台入口" width="100%" /></td>
    <td><img src="docs/screenshots/29_tools_current.jpg" alt="暖色 JellyRadio 工具切换与连续排列的三个调整滑条" width="100%" /></td>
  </tr>
  <tr>
    <td align="center">缓慢旋转的影像菜单 · 镜面入口按钮</td>
    <td align="center">画笔、橡皮、平移 · 笔刷、亮度、对比度</td>
  </tr>
</table>

原版欢迎页与训练工具的设计记录；当前标注工作台使用上方展示的界面。

### 旧版结果反馈与学习记录

以下为早期版本的功能截图，布局与配色可能与当前版本不同。

| 结果对照 | 学习记录 |
| :---: | :---: |
| ![结果反馈](docs/screenshots/05_result_desktop.png) | ![学习记录](docs/screenshots/07_history_desktop.png) |

</details>

## 核心功能

| 模块 | 当前能力 |
| --- | --- |
| 开始标注 | 选择数据集、病例与起始切片，进入同一影像编辑工作台 |
| 对话助手 | “帮我画”切换框选并定位影像；“修正轮廓”“切换橡皮”切换工具；“保存草稿”实际保存修改 |
| Bi-JROS 整例分割 | OASIS 无需框选的14类预测、彩色原始结果、单独评估及多类NIfTI导出；支持逐类修正、保护其他类别、保存并导出修正后的多类标签 |
| MedSAM 辅助勾画 | 用户拖框后执行真实单切片推理，生成本片预览，可继续框选追加、保存草稿或丢弃 |
| 轮廓编辑 | 画笔、橡皮、平移、笔刷大小、撤销上一步、轮廓显隐与按需参考对照 |
| 切片管理 | 缩略图分组浏览、编号跳转、当前片高亮、已保存标记与“只看已保存” |
| 影像显示 | 窗宽窗位、缩放、平移与适应窗口 |
| 我的标注 | 继续草稿、查看已完成版本、下载 NIfTI 与来源记录 |
| 影像资源 | 球面数据集浏览、参考病例轮换卡片、病例档案与相似参考切片查询 |
| 助手与模型 | 查看模型配置状态、选择本地助手或已配置的大模型工具助手，进入高级管理与旧版学习模块 |

### 一次完整的标注

**浏览影像并选片 → 开始标注 → 框选自动分割 → 人工修正 → 保存并确认 → 下载结果**

1. 选择病例，必要时通过切片缩略图或编号跳转确定起始位置。
2. 库内 OASIS 默认用已配置的 Bi-JROS 生成整例多标签初稿。展开“其他标注方式”可使用 MedSAM 框选单个目标，或运行相似切片投票的合并前景基线。使用自己的一例参考 MRI 和标签时，选择“按参考样例分割”。
3. 也可以在病例页直接说“帮我画”：OASIS 且 Bi-JROS 可用时自动执行整例分割；其他情况在 MedSAM 可用时打开框选工作台。MedSAM 需要在目标周围拖框，松手后才真正运行分割。
4. Bi-JROS 选择“修正类别”，或说“修正标签11”，然后使用画笔/橡皮。仅修改当前类别，其他类别受保护；交界调整应先擦除原类别，再切换类别补画。MedSAM 保持二值区域编辑，可用“继续框选追加”保留本片已有区域。
5. 点击“保存草稿”或“丢弃本片修改”再离开；保存后可继续编辑或下载草稿。在“我的标注”打开已存草稿会恢复最近保存的切片和标签。
6. 在局部纠错页，接受本片修改后可以预览前一片或后一片。默认延续当前类别相对初稿的累计修改。查看邻片差异后，点击“接受并保存本片修改”写入该片。
7. 检查轮廓后点击“完成这次标注”，可下载复核版。之后在“我的标注”打开该版本，点“继续修改”建立新草稿。点“返回原版本”可以查看原结果，也可以从那里另建草稿。

确认完成仍由用户点击执行。未处理过的 MedSAM 空任务不能直接确认。“已保存”只表示有保存记录，不代表已经复核。

### 助手与分割工具的分工

| 能力 | 实现与状态 |
| --- | --- |
| 本地助手 | 固定流程引导与明确口令映射，无需大模型密钥；否定句和“怎么保存”等方法问题不触发修改 |
| 大模型工具助手 | 兼容 Chat Completions tools；每次选择一个白名单工具，本机执行，实际回执返回模型；明确口令仍由本地映射执行，避免不必要的网络等待 |
| MedSAM ViT-B | 已完成本地 OASIS CUDA 推理联调；需另行配置源码、权重与 PyTorch 环境 |
| 参考轮廓迁移 | 灰度/HOG 特征与余弦相似检索的传统基线，不是 Bi-JROS 或深度分割模型 |
| Bi-JROS | 官方95.ckpt严格加载，25个本地OASIS文件已真实推理；分割分支实验性上线，训练数据重叠未核实 |

模型失败会报告错误，不会用传统基线冒充模型结果。模型状态中的“已配置”表示配置路径存在，不保证当前环境一定能成功推理。

### 保留的学习模块

参考影像可从侧栏直接进入。练习、测验、分级提示、评分反馈及历史学习记录保留在 **助手与模型 → 开发者接入设置 → 旧版学习模块**；它们不是当前标注主流程。旧版训练分数与当前 MedSAM 标注结果应分别理解。

## 快速开始

仓库包含预构建的 `frontend/dist`，仅运行页面无需安装 Node.js。**数据、模型权重、Python 环境及 `.env` 不随仓库提供**；克隆代码不会自动得到演示机上的 OASIS 与 MedSAM。

| 环境 | 要求 |
| --- | --- |
| Web 后端 Python | 3.11 或 3.12，启动脚本创建项目 `.venv` |
| Node.js | 18+，仅修改或重新构建前端时需要 |
| 默认数据 | 首次初始化下载约 28 MB 的 MSD 海马数据，或提供已有数据包 |
| MedSAM | 另配独立 PyTorch 环境、MedSAM 源码和 ViT-B 权重；本次验证使用 NVIDIA CUDA |
| OASIS | 自行准备符合导入格式的本地配对影像、标签及参考 atlas |

### 1. 获取与启动

```bash
git clone https://github.com/MyDear725/zhisuyiying.git
cd zhisuyiying
```

Windows PowerShell，在项目根目录运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Linux / macOS 提供 Bash 启动入口：

```bash
bash start.sh
```

脚本创建环境、安装依赖、初始化默认海马数据与索引并启动服务；后续启动复用已有文件。本次完整演示验证环境为 Windows，其他系统的模型环境需另行验证。

### 2. 打开页面

| 页面 | 默认地址 |
| --- | --- |
| 标注工作区（首页也重定向到这里） | http://127.0.0.1:8000/annotation |
| 我的标注 | http://127.0.0.1:8000/annotation?tab=records |
| 助手与模型 | http://127.0.0.1:8000/assistant |
| 数据集浏览 / 参考影像 | http://127.0.0.1:8000/atlas / http://127.0.0.1:8000/reference |
| API 文档 | http://127.0.0.1:8000/docs |

启动脚本默认端口是 **8000**；此前本机演示和标注浏览器测试使用 **8003**。需要一致时运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 8003
```

运行时保持启动窗口打开，按 Ctrl+C 停止。不能双击 `frontend/dist/index.html` 代替启动服务。

<details>
<summary>指定 Python 与已有海马数据包</summary>

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Python "C:/path/to/python.exe" -Archive "D:\data\Task04_Hippocampus.tar"
```

请替换为本机实际路径。Linux / macOS 可用 `PYTHON=/path/to/python3.12 ARCHIVE=/path/to/Task04_Hippocampus.tar bash start.sh`。

</details>

### 3. 导入本地 OASIS

默认启动不会下载 OASIS。完成默认初始化后，准备以下目录结构：

```text
OASIS/
├── Testvol/0067_MR2-1_vol.nii.gz
└── Testseg/0067_MR2-1_seg.nii.gz
atlas/
├── atlas_vol.nii
└── atlas_seg_14labels.nii
```

在项目根目录执行（替换为实际数据目录）：

```powershell
.venv\Scripts\python.exe scripts\import_oasis.py --root "D:/data/OASIS" --atlas "D:/data/atlas"
```

这是针对本次本地衍生数据布局的导入器，不是任意 OASIS 发布版本的通用导入器。它要求配对文件及标签值符合配置，保留 Testvol 的评估身份，只将单独 atlas 加入参考库。导入后刷新页面。细节见[交付说明](docs/10_guided_oasis_delivery.txt)。

## 模型与助手配置

参考 `.env.example`，在项目根目录创建或编辑 `.env`，保留已有配置，修改后重启后端。

### MedSAM 真实推理

先在独立 Python 环境中准备 MedSAM 所需依赖、源码及 `medsam_vit_b.pth`，再填写实际路径：

```dotenv
ZSYY_MODEL_PYTHON=D:/your-model-env/python.exe
ZSYY_MEDSAM_SOURCE=E:/MedSAM-main
ZSYY_MEDSAM_CHECKPOINT=E:/MedSAM-main/work_dir/MedSAM/medsam_vit_b.pth
```

本次验证环境为 PyTorch 2.7.0+cu126、RTX 4060 Laptop。Web 后端仍使用项目 `.venv`；GPU 依赖不在 Web 依赖清单中。未配置模型时，仍可运行页面、使用传统参考迁移及人工编辑，但 AI 框选不可用。

模型只接收当前切片像素与用户框，不接收目标参考标签。当前预处理为百分位归一化、1024 双线性缩放，推理来源写入导出记录；功能联调不等于复现论文精度。

### 使用一例有标签的脑 MRI 分割新病例

在“开始标注”选择 **按参考样例分割**。分别选择参考 MRI 和配套的整数标签，两者均支持 `.nii` 或 `.nii.gz`。目标可从已有 OASIS 病例选择，也可以只上传 MRI。三份体数据需预处理到相同的 OASIS 网格，转为 RAS 方向后的尺寸为 160 × 192 × 224，分辨率为 1 mm。本地演示可选择 `data/raw/oasis_local/paired/imagesTr/oasis_atlas.nii.gz` 和 `labelsTr` 下的同名文件作样例。

点击 **按参考标签分割**，或在本页向助手说“按样例分割”。Bi-JROS 的配准解码器计算参考和目标之间的变形场，用最近邻插值将参考标签迁移到目标。此分支需要 CUDA，使用固定权重。每次使用一个完整的三维参考病例，前景编号取自参考标签（整数 1–255）。进入工作台后，可选择类别、按需调用 MedSAM 修正局部、保存草稿并从“我的标注”续作。下载包中包含目标原始空间的多类候选、修正结果及参考数据指纹。

### Bi-JROS 实验性整例分割

下载[官方源码](https://github.com/Coradlut/Bi-JROS)与[作者发布的95.ckpt](https://huggingface.co/jiawang0704/Bi-JROS-Step1/tree/main)，使用含PyTorch、NumPy和SciPy的独立模型环境，在 `.env` 中配置：

```dotenv
ZSYY_MODEL_PYTHON=D:/your-model-env/python.exe
ZSYY_BIJROS_SOURCE=E:/Bi-JROS
ZSYY_BIJROS_CHECKPOINT=E:/models/95.ckpt
```

重启后选择 OASIS → **Bi-JROS 自动分割整例（实验）** → 开始标注。只支持本次已验证的160×192×224全脑数据；不能直接用于局部海马影像。原始预测包含背景和13个前景类别，解剖名称待核实，因此按原始标签编号显示。画笔按所选类别修改，保存时保护其他类别；原始多类文件不被覆盖。已确认版本有独立修正快照。

25个文件、13个编号前缀的本地验证中，原始尺寸前景类别平均Dice为 **0.8084**，128³预处理尺寸为 **0.8199**。这些数值是本地参考一致性，权重训练重叠与参考标签来源未核实，不能视为独立论文复现结果。没有用Testseg重新训练或调参。官方完整前向与平台分割分支在首例的目标logits差值为0。

详见[真实推理与接入说明](docs/12_BiJROS真实推理与接入说明.txt)与[逐例验证数据](docs/bi_jros_validation_results.json)。

### 可选大模型工具助手

```dotenv
ZSYY_AGENT_BASE_URL=https://your-provider/v1
ZSYY_AGENT_MODEL=your-model
ZSYY_AGENT_API_KEY=your-key
```

在“助手与模型”中切换到已配置的大模型。仅发送任务文字、有限工作流状态与工具执行回执，不上传 MRI、参考标签、文件路径或密钥；明确口令仍由本地工具映射执行。所选服务须支持 `tools` / `tool_calls`。远程模型不会自动审批标签。本地助手已通过真实浏览器全流程测试；大模型工具选择、非法调用拦截和回执通过模拟服务测试，尚未完成真实远程大模型联调。密钥只保留在本机 `.env`，不要提交 Git。

## 数据与结果说明

| 数据 | 当前演示范围 | 用途 |
| --- | --- | --- |
| MSD Task04_Hippocampus | 默认导入 260 个带标签局部 MRI：156 个参考病例、104 个练习/评估病例 | 海马参考学习、训练及标注演示 |
| 本地 OASIS 衍生数据 | 本次导入 25 组测试影像/标签和 1 个参考 atlas，体积尺寸 160×192×224 | 全脑影像浏览、框选辅助标注与参考对照 |

这些数量是当前导入结果，不是仓库内附带的数据，也不是整个 OASIS 数据集的规模。OASIS 本地标签值为 `0,1,11,22,33,44,46,47,48,49,50,51,52,55`；结构名与标签生成方式待核实，不能直接称为已验证人工金标准。参考对照与传统基线合并 13 个非零类，MedSAM 则输出用户框选区域的二值轮廓。没有配对标签的 TrainVal 本次未导入；任意无标注病例上传流程尚未实现。

参考库与待标注数据按文件分组；海马受试者映射、OASIS atlas 身份并未充分核实，不宣称严格受试者独立评测。数据出处和许可见[数据说明](docs/07_数据来源引用与许可.md)及[OASIS 导入说明](docs/10_guided_oasis_delivery.txt)；仓库不分发原始数据或模型权重。

### 保存、复核与导出

- 候选草稿与人工复核版本分别保留。按需开启参考对照后才请求对应参考掩膜。
- 导出 ZIP 包含 NIfTI 与 `manifest.json`。Bi-JROS 额外提供 `*_edited_multiclass.nii.gz`（逐类修正结果，清单中的 `primary_annotation_file`）和不可覆盖的 `*_bi_jros_raw_multiclass.nii.gz`；旧二值结果继续保留。各文件恢复到输入影像空间，记录版本、复核状态和来源。旧版二值修改不自动猜测类别，未修改切片继承原始预测，不代表已审核。
- MedSAM 逐片标注导出为 `scope=partial_slices`。未处理切片填零，**不代表阴性或完整分割**；覆盖索引的坐标系与切面另记在 `coverage_space` 中。
- Bi-JROS 导出额外包含不可覆盖的原始多类 NIfTI；“评估原始多类预测”计算原始结果的13类 Dice，与人工编辑分开。单样例入口保存原始迁移结果和逐类修正结果，标签清单来自上传样例。
- 当前不对 MedSAM 用户选区计算整例 Dice/IoU，因为用户选区与数据集全脑合并参考不是同一目标。传统整例候选仍可通过独立评估接口比较参考标签；人工修正后的分数不代表纯模型性能。
- 本项目用于本地标注与教学演示，不提供诊断。`X-Demo-Role` 是演示角色机制，不是生产级身份鉴权；默认仅监听 `127.0.0.1`。

## 开发与验证

### 代码入口

| 位置 | 内容 |
| --- | --- |
| `frontend/src/pages/Annotation.tsx` | 病例选择、起始切片与标注记录 |
| `frontend/src/pages/AnnotationEditor.tsx` | 对话工具动作、编辑、保存与确认 |
| `frontend/src/components/SliceNavigator.tsx` / `SliceViewer.tsx` | 切片管理与影像画布 |
| `frontend/src/pages/AssistantSettings.tsx` | 助手和模型配置状态 |
| `frontend/src/pages/Atlas.tsx` / `Reference.tsx` | 数据集浏览与参考库 |
| `backend/app/assistant.py` / `workflow.py` | 口令解析、任务记录与结果导出 |
| `backend/app/model_runtime.py` / `scripts/medsam_worker.py` | MedSAM独立进程推理 |
| `backend/app/bi_jros.py` / `scripts/bi_jros_worker.py` / `scripts/validate_bi_jros.py` | Bi-JROS推理、不可变多类结果与离线验证 |
| `scripts/import_oasis.py` | 本地 OASIS 配对数据导入 |
| `backend/app/main.py` | API 路由；完整接口见运行服务的 `/docs` |
| `data/` / `.env` | 本机数据、记录与配置，不提交 Git |

### 前端开发

先启动后端，再运行：

```bash
cd frontend
npm ci
npm run dev
```

开发页面默认在 `http://127.0.0.1:5173`，API 默认代理到 `127.0.0.1:8000`。若后端使用 8003，PowerShell 中先设置 `$env:VITE_API_TARGET="http://127.0.0.1:8003"`。完成修改后运行 `npm run build` 更新 `frontend/dist`；Windows 可使用 `npm.cmd`。

### 验证记录与命令

2026-11-29 本地验证：**61 项后端测试通过，5 项标注浏览器测试通过，前端构建通过**。浏览器覆盖对话切换工具、OASIS 真实 CUDA 分割、修正保存、切片管理、复核下载、移动布局及资源浏览；不是临床有效性或完整算法精度评测。

```powershell
# 项目根目录：后端测试使用临时数据库副本
.venv\Scripts\python.exe -m pytest backend/tests -q

# 浏览器测试：先启动用于测试的服务
cd e2e
npm.cmd ci
npx.cmd playwright test -c annotation.config.ts
```

当前标注浏览器测试默认使用已安装的 Edge 与 `http://127.0.0.1:8003`，并依赖已导入的 25 组 OASIS、本机 MedSAM、Bi-JROS源码/权重及 CUDA；这是当前演示环境的集成测试，不是全新克隆即可运行的通用测试。测试会新增标注记录，应使用数据副本启动服务；可通过 `ZSYY_DATA_DIR`、`ZSYY_DB_PATH` 设置后端测试数据位置，通过 `E2E_BASE_URL` 指定浏览器测试地址。

初始化命令 `python scripts/init_data.py` 用于默认数据，`python scripts/build_index.py` 重建索引。`init_data.py --reset-db` 会清空数据库与记录，普通升级不需要运行。

## 项目文档

| 文档 | 定位 |
| --- | --- |
| [Bi-JROS真实推理与接入](docs/12_BiJROS真实推理与接入说明.txt) | 当前分割接入范围、验证结果与复现配置 |
| [对话工具与影像浏览更新](docs/11_对话工具与影像浏览更新.txt) | 最新交互、口令和切片管理说明 |
| [OASIS 与 MedSAM 交付说明](docs/10_guided_oasis_delivery.txt) | 数据导入、模型配置与导出边界；对话部分以最新更新为准 |
| [Bi-JROS 开发规划](docs/08_十二月演示与BiJROS开发提示词.txt) | 后续方案，不表示已全部实现 |
| [第一版标注工作流记录](docs/09_标注工作流交付记录.txt) | 历史实现记录 |
| [早期需求](docs/01_开发规划与需求说明.md) / [架构](docs/02_系统架构与数据流.md) / [API](docs/03_API文档.md) | 旧版设计背景，当前接口以代码与 `/docs` 为准 |
| [历史测试](docs/04_测试报告.md) / [旧版演示指南](docs/05_演示操作指南.md) / [旧版限制](docs/06_已知限制与后续扩展.md) | 对应旧版学习模块，不作为新版完整功能清单 |
| [数据来源与许可](docs/07_数据来源引用与许可.md) / [界面截图](docs/screenshots/) | 数据说明与展示素材 |

## 版本保留

此前稳定功能位于 `main`；Bi-JROS 初次接入保留在 `feat/bi-jros-oasis-validation`；逐类修正与单助手闭环位于 `feat/class-review-agent-loop`，尚未合并主分支。合并前的旧版保留在 [backup/main-before-agent-oasis-2026-11-29](https://github.com/MyDear725/zhisuyiying/tree/backup/main-before-agent-oasis-2026-11-29)，新版开发分支 [feat/guided-annotation-oasis](https://github.com/MyDear725/zhisuyiying/tree/feat/guided-annotation-oasis) 也继续保留。Git 分支备份只覆盖代码；切换旧版前应另行备份本机数据和记录。

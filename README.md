> 最新更新：对话口令可切换框选/修正并保存草稿；恢复数据集浏览、参考影像和切片管理。见 [更新说明](docs/11_对话工具与影像浏览更新.txt)。

> **2026-11-29 第二版：单助手引导标注 + 本地 OASIS + MedSAM 实推理。** 默认首页直接进入标注；不再逐步点击执行轨迹。详细启动、数据来源限制与模型配置见 [新版交付说明](docs/10_guided_oasis_delivery.txt)。旧版学习模块仍可从“助手与模型 → 开发者接入设置”进入。

<div align="center">

# 智溯医影

### 让每一次阅片，都成为理解的开始。

医学影像智能标注工作台 · 保留影像学习与轮廓勾画训练模块

**真实 MRI · 自主勾画 · 相似病例参考 · 逐像素反馈**

<sub>React 18 &nbsp; / &nbsp; TypeScript &nbsp; / &nbsp; FastAPI &nbsp; / &nbsp; SQLite</sub>

<br />
<br />

[界面预览](#界面预览) · [核心功能](#核心功能) · [快速开始](#快速开始) · [开发指南](#开发指南) · [项目文档](#项目文档)

</div>

---

## 关于项目

**2026-11-29 标注工作流演示版**：打开 `/annotation`，切换教师演示角色，完成计划、真实候选生成、人工修正、审核、三维 NIfTI 导出及独立 Dice/IoU 验证。欢迎页入口现指向标注工作台，原有学习模块仍可从侧栏访问。

当前是**固定技能编排 + 检索标签迁移基线**，任务说明只用于记录，没有调用 LLM；Bi-JROS 尚无适配完成的海马权重，不能宣称已接入。数据初始化仍要求影像与标签配对，无标注新病例导入待实现。此版本只用于本机演示。

- [完整开发提示词与 Bi-JROS 接入计划](docs/08_十二月演示与BiJROS开发提示词.txt)
- [本次交付与验证记录](docs/09_标注工作流交付记录.txt)

标签审核页默认不请求目标 GT；勾选对照后才读取。导出 ZIP 包含恢复到原始影像空间的二值标签 `.nii.gz` 与 `manifest.json`（来源、版本、父版本、审核记录、仿射与尺寸）。独立验证计算整个三维病例的 Dice/IoU，人工修正后的分数不代表纯模型性能。

新增接口（均需 `X-Demo-Role: teacher`）：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/admin/workflow/plan` | 创建固定工作流计划：case_id、instruction、method |
| POST | `/api/admin/workflow/runs/{id}/execute` | 执行一次候选生成，重复请求返回 409 |
| GET | `/api/admin/workflow/runs` | 最近 50 条任务与审核状态 |
| GET | `/api/admin/labels/{id}/export` | 导出 NIfTI 与来源记录 ZIP |
| GET | `/api/admin/labels/{id}/evaluation` | 单独计算整例 Dice/IoU |

修改过标签切片读取接口：`/api/admin/labels/{id}/slices/{index}` 默认不返回 GT，需要显式 `?include_gt=true` 才提供对照。

本次新增测试：`python -X utf8 -m pytest backend/tests -q`；浏览器测试先启动独立数据副本服务，再在 `e2e` 下运行 `npx playwright test -c annotation.config.ts`（默认本机 8003 端口与 Edge，可调整配置）。浏览器测试会新增任务与测试标注，请勿指向生产数据。

智溯医影将影像观察、轮廓勾画、参考学习与结果复盘串联在一个工作台中。学生在真实 MRI 切片上完成练习，按需获取分级提示，提交后对照标准标注查看遗漏与多画区域。

当前 Demo 以**脑部海马**为训练对象，支持学生与教师两种演示角色。无需 GPU 或第三方模型 API 密钥，即可在本地运行。

| 260 个带标签三维影像 | 104 道训练题 | 156 个参考病例 |
| :---: | :---: | :---: |
| MSD Task04_Hippocampus | 65 道练习 · 39 道测验 | 用于相似检索与学习对照 |

> 以上为默认数据集初始化后的规模；每道题包含 3 张矢状面目标切片。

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

### 原版界面与绘制工具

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

欢迎页采用深色全屏影像背景，功能区延续米色与暖棕色。角色选择、题库筛选、绘制工具与滑动提交分别采用 GooeyNav、PillNav、JellyRadio、SlideCommit 交互。

<details>
<summary>查看结果反馈与学习记录示例</summary>

以下为早期版本的功能截图，布局与配色可能与当前版本不同。

| 结果对照 | 学习记录 |
| :---: | :---: |
| ![结果反馈](docs/screenshots/05_result_desktop.png) | ![学习记录](docs/screenshots/07_history_desktop.png) |

</details>

## 核心功能

| 模块 | 可以做什么 |
| --- | --- |
| **练习与测验** | 按完成状态、收藏和错题筛选；练习支持分级提示，测验用于独立作答 |
| **影像工作台** | 切片浏览、缩放与平移、画笔与橡皮、笔刷大小、窗宽窗位、轮廓显隐、草稿保存与恢复 |
| **学习参考库** | 浏览参考病例；按相似切片、参考轮廓和观察要点逐级学习 |
| **提交与反馈** | 对照原图、学生轮廓与标准标注，查看正确覆盖、漏画、多画及 Dice、IoU、面积差 |
| **复习与记录** | 查看历史作答、同题前后对比与 Dice 趋势，结合错题本获得复习建议 |
| **教师管理** | 管理题目发布状态与教学说明，预览答案标签，生成、导入、编辑与审核候选标签 |

### 一次完整的练习

**选择题目 → 观察切片 → 自主勾画 → 按需参考 → 提交答案 → 对照复盘**

- 在标有 **★** 的目标切片上完成整个海马的轮廓。
- 需要帮助时逐级打开提示；提示使用情况会记录在作答中。
- 向右滑动操作条保存草稿或提交答案；提交后查看逐像素对照。

### 当前实现

相似检索使用**归一化灰度与 HOG 特征、余弦相似度及 Top-K 检索**。查询仅使用切片影像强度，检索范围限定在学习参考库，并排除当前影像。结果反馈基于轮廓重叠与可追溯规则生成。

## 快速开始

仓库已包含构建好的 `frontend/dist`，**仅运行演示无需安装 Node.js**。

| 环境 | 要求 |
| --- | --- |
| Python | **3.11 或 3.12**，与项目依赖配置匹配 |
| Node.js | **18+**，仅修改或重新构建前端时需要 |
| 网络 | 首次安装依赖、下载约 28 MB 的数据集时需要 |

### 1. 获取项目

在 GitHub Desktop 中选择 **Clone repository**，或执行：

```bash
git clone https://github.com/MyDear725/zhisuyiying.git
cd zhisuyiying
```

私有仓库需要先登录有访问权限的 GitHub 账号。

### 2. 启动服务

**Windows · PowerShell**

在项目根目录打开 PowerShell，运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

**Linux / macOS · Bash**

```bash
bash start.sh
```

启动脚本会依次创建虚拟环境、安装依赖、初始化数据与检索索引，然后启动服务。依赖及数据准备完成后，后续启动会复用已有文件。

### 3. 打开浏览器

| 入口 | 地址 |
| --- | --- |
| 欢迎首页 | http://127.0.0.1:8000 |
| 功能工作台首页 | http://127.0.0.1:8000/home |
| API 交互文档 | http://127.0.0.1:8000/docs |

运行时保留启动窗口；在窗口中按 **Ctrl+C** 停止服务。

<details>
<summary>端口占用、本地数据包与 Python 路径</summary>

**换用 8001 端口**

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Port 8001
```

然后访问 `http://127.0.0.1:8001`。

**使用已有数据包**

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Archive "D:\data\Task04_Hippocampus.tar"
```

Linux / macOS：`ARCHIVE=/path/to/Task04_Hippocampus.tar bash start.sh`。

**指定 Python 解释器**

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Python "C:\path\to\python.exe"
```

请使用本机实际的 Python 3.11 或 3.12 路径。不能直接双击 `frontend/dist/index.html` 运行，页面需要后端提供影像接口。

</details>

## 开发指南

### 目录导航

```text
zhisuyiying/
├── frontend/
│   ├── src/pages/       页面：欢迎页、题库、工作台等
│   ├── src/components/  影像查看器与交互组件
│   └── dist/            已构建的前端页面
├── backend/
│   ├── app/             API、数据访问、检索与评分
│   └── tests/           后端测试
├── config/              数据集与检索配置
├── scripts/             数据初始化及维护脚本
├── e2e/                 Playwright 端到端测试
├── docs/                设计文档、操作指南、截图与数据许可
├── data/                本地生成的数据与学习记录（不提交 Git）
├── start.ps1            Windows 启动入口
├── start.sh             Linux / macOS 启动入口
└── .env.example         环境变量示例
```

### 修改前端

```bash
cd frontend
npm ci
npm run dev
```

开发地址为 `http://127.0.0.1:5173`，需要同时运行后端服务。开发服务器会将 `/api` 请求代理至后端。

完成修改后，在 `frontend` 目录执行 `npm run build`，更新随仓库提供的 `dist`。Windows PowerShell 若限制 npm 脚本执行，可使用 `npm.cmd ci`、`npm.cmd run dev` 和 `npm.cmd run build`。

| 修改内容 | 主要文件 |
| --- | --- |
| 欢迎页与旋转影像 | `frontend/src/pages/Welcome.tsx`、`Welcome.css` |
| 练习工具与作答流程 | `frontend/src/pages/Workbench.tsx` |
| 全局界面样式 | `frontend/src/styles.css` |
| 交互组件 | `frontend/src/components/` |
| 后端接口 | `backend/app/main.py` |

<details>
<summary>数据维护与测试命令</summary>

以下 Python 命令在已激活项目虚拟环境后执行。

| 命令 | 作用 |
| --- | --- |
| `python scripts/init_data.py` | 下载、校验与初始化数据 |
| `python scripts/build_index.py` | 重建相似检索索引 |
| `python scripts/init_db.py` | 创建数据库表结构 |
| `python scripts/reset_learning_records.py --yes` | 清空本机学习记录，保留题库与标签 |
| `cd backend && python -m pytest -q` | 运行后端测试，数据相关测试需先初始化数据 |
| `cd e2e && npm ci && npx playwright install chromium && bash run_e2e.sh` | 在 Bash 环境运行浏览器端到端测试 |

`init_data.py --reset-db` 会清空数据库与学习记录，请仅在确实需要重新初始化时使用。原有测试报告记录的是对应版本的结果，不代表当前版本已完成全量回归。

</details>

## 项目文档

| 了解设计 | 使用与维护 |
| --- | --- |
| [开发规划与需求](docs/01_开发规划与需求说明.md) | [演示操作指南](docs/05_演示操作指南.md) |
| [系统架构与数据流](docs/02_系统架构与数据流.md) | [已知限制与后续扩展](docs/06_已知限制与后续扩展.md) |
| [API 文档](docs/03_API文档.md) | [数据来源、引用与许可](docs/07_数据来源引用与许可.md) |
| [历史测试报告](docs/04_测试报告.md) | [界面截图](docs/screenshots/) |

## 数据与使用边界

数据来自 **Medical Segmentation Decathlon · Task04_Hippocampus**，按 **CC-BY-SA 4.0** 提供。仓库不包含数据集文件，首次运行由初始化脚本下载。出处、许可链接与派生处理说明见[数据许可文档](docs/07_数据来源引用与许可.md)。

<details>
<summary>查看数据范围与演示限制</summary>

- 影像为海马附近的局部裁剪 T1 MRI，并非完整脑部影像；影像数量不等于受试者数量。
- 数据集没有可靠的影像—受试者映射，题库分组不保证受试者独立。
- Dice、IoU 衡量轮廓与标准标注的重叠一致性，不能直接代表全部医学学习能力。
- 学生 / 教师角色切换用于本地演示，不是生产级权限控制。
- 软件用于教学辅助，不提供临床诊断结论；演示分数不等同于科研实验结果。

</details>

---

<div align="center">
<sub>智溯医影 · 从观察到理解</sub>
</div>

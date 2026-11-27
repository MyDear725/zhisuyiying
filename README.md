# 智溯医影 —— 移动影像学习与训练工作台（Demo）

面向医学专业学生的医学影像**结构识别与轮廓勾画**训练软件。第一版聚焦**脑部海马**：在真实 MRI 切片上自主勾画整个海马 → 按需查看相似参考病例 → 提交 → 与数据集标准标注逐像素对照 → 查看规则反馈 → 加入错题本并再次练习。

> 定位：教学辅助软件，**不提供临床诊断结论**。所有分数只反映学生轮廓与数据集标准标注的重叠一致性。

![首页](docs/screenshots/01_home_empty_desktop.png)

![训练工作台](docs/screenshots/03_workbench_desktop.png)

## 功能一览

| 模块 | 已实现内容 |
|---|---|
| 界面 | 深色国际化设计：左侧分支树形目录（展开时绘出连接线、当前页高亮，手机上为抽屉）；首页聚光灯色彩网格（指针附近卡片显色），插图来自参考库真实切片 |
| 真实数据 | MSD Task04_Hippocampus（260 个带标签三维 MRI），自动下载、SHA-256 校验、安全解压、配对与方向校验、RAS 规范化 |
| 题库 | 104 道题（65 练习 + 39 测验），每题 3 张矢状面目标切片；未完成/已完成/收藏/错题筛选 |
| 训练工作台 | 真实切片、切片切换、缩放/平移/双指缩放、窗宽窗位、鼠标与触屏绘制、画笔/橡皮/撤销/重做/清空、笔刷大小、轮廓显隐、草稿自动保存与恢复 |
| 相似检索 | 归一化灰度 + HOG 特征、余弦相似度、Top-K；只用查询切片影像强度，排除当前影像，检索库仅为学习参考库 |
| 分级提示 | 提示一（相似切片无轮廓）→ 提示二（参考轮廓）→ 提示三（教师观察要点），使用记录区分自主/辅助作答 |
| 结果反馈 | 原图 / 学生掩膜 / 标准掩膜 / 叠加对照（正确覆盖、漏画、多画），Dice、IoU、mm² 面积差，9 条可追溯的规则反馈 |
| 学习记录 | 历史作答、Dice 趋势、同题前后对比、错题本、基于真实记录的复习推荐（显示理由） |
| 教师管理 | 数据导入状态、题目发布/停用、教学说明编辑、答案标签预览与切换、候选标签生成/导入/编辑/确认/驳回、练习统计 |

## 运行环境（实际验证）

| 项目 | 验证过的版本 |
|---|---|
| 操作系统 | SUSE Linux Enterprise 15 SP7，aarch64 |
| Python | 3.11.7（要求 3.11 或 3.12；scikit-image 0.24 无 3.13 轮子） |
| Node.js | 22.23.4（仅在需要重新构建前端时使用；要求 18+） |
| 浏览器 | Chromium 131（Playwright headless，桌面 1366×860 与手机 390×844） |

**未验证**：Windows 上的 `start.ps1`（验证环境中无法运行 PowerShell）、macOS、Docker（验证环境无 Docker，因此未提供 Docker Compose）。

## 快速开始

压缩包内已包含预构建的前端（`frontend/dist`），因此**只需 Python 即可运行**；首次启动会自动下载约 28 MB 的数据集。

### Linux / macOS

```bash
unzip zhisuyiying-demo-source.zip && cd zhisuyiying
./start.sh
# 已有数据包时：ARCHIVE=/path/to/Task04_Hippocampus.tar ./start.sh
# 端口/地址：ZSYY_PORT=8000 ZSYY_HOST=127.0.0.1 ./start.sh（默认只监听本机）
```

### Windows PowerShell

```powershell
Expand-Archive zhisuyiying-demo-source.zip; cd zhisuyiying-demo-source\zhisuyiying
powershell -ExecutionPolicy Bypass -File .\start.ps1
# 已有数据包时：.\start.ps1 -Archive D:\data\Task04_Hippocampus.tar
```

启动后访问 **http://127.0.0.1:8000**，接口文档（OpenAPI）位于 http://127.0.0.1:8000/docs 。

脚本依次执行：创建 `.venv` → 按 `backend/requirements.lock.txt` 安装依赖 → （如无 `frontend/dist`）构建前端 → （如无数据库）运行 `scripts/init_data.py` → 启动 `uvicorn`。

### 手动步骤（等价于脚本）

```bash
python3.11 -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r backend/requirements.lock.txt
python scripts/init_data.py                              # 或 --archive <本地 tar>
(cd frontend && npm ci && npm run build)                 # 可选：重新构建前端
cd backend && uvicorn app.main:app --host 127.0.0.1 --port 8000
```

开发模式：后端 `uvicorn app.main:app --reload`，前端 `cd frontend && npm run dev`（http://127.0.0.1:5173，自动代理 `/api`）。

## 常用脚本

| 命令 | 作用 |
|---|---|
| `python scripts/init_data.py [--archive X] [--reset-db]` | 数据下载/校验/派生/分组/题库/检索索引/入库；`--reset-db` 会清空学习记录 |
| `python scripts/build_index.py` | 修改检索参数后单独重建检索索引并输出自检结果 |
| `python scripts/init_db.py` | 只创建数据库表结构 |
| `python scripts/reset_learning_records.py --yes` | 清空作答、草稿、提示、错题收藏（保留题库与标签） |
| `cd backend && python -m pytest -q` | 后端测试（30 项，需先初始化数据） |
| `cd e2e && npm ci && npx playwright install chromium && ./run_e2e.sh` | 浏览器端到端测试（使用临时数据库，自动截图到 docs/screenshots） |

## 目录结构

```
zhisuyiying/
├── backend/            FastAPI 后端（app/）与 pytest 测试（tests/），依赖与锁定文件
├── frontend/           React + TypeScript + Vite 前端源码；dist/ 为预构建产物
├── e2e/                Playwright 端到端测试与运行脚本
├── scripts/            数据初始化、索引、数据库、清空记录脚本
├── config/             数据集配置（切面、切片筛选规则、分组、检索参数）
├── docs/               规划、架构、API、测试报告、演示指南、限制、数据许可、截图
├── data/               运行时生成（raw/ 原始数据、derived/ 派生数据、app.db），不在压缩包内
├── start.sh / start.ps1
└── .env.example
```

## 文档

- [开发规划与需求说明](docs/01_开发规划与需求说明.md)
- [系统架构与数据流](docs/02_系统架构与数据流.md)
- [API 文档](docs/03_API文档.md)
- [测试报告](docs/04_测试报告.md)
- [Demo 演示操作指南](docs/05_演示操作指南.md)
- [已知限制与后续扩展](docs/06_已知限制与后续扩展.md)
- [数据来源、引用与许可](docs/07_数据来源引用与许可.md)
- [真实运行截图](docs/screenshots/)

## 重要说明

- 数据为海马附近的**局部裁剪** T1 MRI，不是完整脑部影像；260 个影像**不等于** 260 位患者。
- 数据集没有可靠的影像-受试者映射，题库分组**不保证受试者独立**，Demo 中的分数不是科研实验结果。
- 角色切换（学生/教师）只是本地演示功能，**不是生产级权限控制**。
- 默认不调用任何付费模型 API，不需要 GPU，不需要第三方密钥，不向外部上传数据。

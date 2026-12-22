# 协作标注 · 首轮前后端联调

日常使用请从[平台首页说明](../README.md)启动。以下命令仅用于隔离的合成数据联调，账号和病例不会进入实际平台。

首轮覆盖[双人开发协议](../contracts/collab/v1/README.md)中的 A01–A03 和 B01–B03。研究生能打开学生提交的同一份修订，查看笔迹、原框和疑问原文。

## 一次启动前端和协作后端

在 Windows 的仓库根目录打开 PowerShell。首次使用请安装 Python 3.12、Node.js 20 或更高版本，再安装依赖。已有相同环境可直接进入 `frontend` 运行最后一条命令。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt
cd frontend
npm ci
npm run dev:collab
~~~

打开 [协作标注](http://127.0.0.1:5173/collab)。首次启动会显示四个随机口令，请当场保管。点击风景卡后，填写对应身份的口令。账号和权限由后端核验。刷新页面需重新登录，之前保存的任务和修订仍在。关闭时在终端按 Ctrl+C。

| 启动方式 | 合成库及用途 |
| --- | --- |
| `npm run dev:collab` | 默认库已给 `student` 预派一例，登录后点「继续标注」 |
| `npm run dev:collab -- --unassigned` | 使用另一套库，从管理员建项目和派单开始 |
| `npm run dev:collab -- --instance 2` | 切换实例编号。遗失口令或需要全新数据时选一个未用过的编号 |
| `npm run dev:collab:mock` | 可选的旧协议模拟服务，使用内存和演练口令，重启清空 |

真实协作模式占用 5173 和 8092，模拟模式占用 5173 和 8091。启动器优先使用 `PYTHON` 指向的解释器，其次是仓库根目录的 `.venv`。协作库位于 `.run/collab-v1/`，默认仅包含一例 16 × 16 × 16 合成影像。不要将医院原库改作协作库。

## 验收交接

1. **管理员 admin**　在「项目派单」点「新建项目」，填名称，选择数据集和起稿方法。指定初学者 `student`、研究生 `reviewer` 和终审医生 `doctor`，创建项目后选中合成病例并确认派单。可以在「刷新进度」查看交接状态。管理员也可以是学生，个人收件箱只显示分配给本人的病例。
2. **初学者 student**　进入「我的任务」。已有草稿可点「继续标注」，新派病例点「开始标注」。可手绘起稿，或使用项目指定且可用的整例方法。选择单个标签，画一笔并「保存本片」。点「框选提问」，在主图拖出矩形，写下疑问并「记录疑问」。点「提交复核」并确认，提交稿锁定，可在「已提交」里查看。
3. **研究生 reviewer**　从「复核收件箱」或「我的标注」点「继续复核标注」。仅提供只读权限的协议模拟服务仍显示「查看学生稿」。比对版本、切面、片号和类别，首条疑问自动定位。点击其他疑问可查看相应原框。在可编辑的工作单上，手动精修后点「保存本片」新增修订。统一平台还支持 3D、Agent 复核和历史恢复。复核后点击「提交医生终审」并再次确认。
4. **终审医生 doctor**　收到送审的病例后打开送审稿，核对疑问和标注，点击「确认终审通过」。通过后可从「终审档案」回看。暂未开放返修和模型更新。

每次切换账号先「退出登录」。新派单可点「刷新任务」。全部标签模式仅供对照。切片前先保存笔迹。遇到版本冲突，只有明确选择「放弃笔迹并刷新」才会放弃当前本地修改。三个切面及缩略图均带工作单和修订信息，合成库只提供二维切面。统一平台另有受工作单权限约束的 3D、助手纠错和终审导出。

## 使用真实平台

从仓库根目录运行 `python scripts/start_platform.py`。浏览器打开 [统一入口](http://127.0.0.1:8078/) 后，由管理员从原有数据集派单，也可以在「开始标注」页选好样本再点击「分配此病例」。团队库与个人库共用原始影像，版本和权限分开存储。统一入口需要将整个 `/api` 指向同一个平台服务。请不要配置单独的 `COLLAB_API_TARGET`，该选项只用于协议联调。

## 浏览器验收

安装后端测试依赖（含 pytest），在仓库根目录运行以下命令。测试使用临时库和独立端口。真实服务用例覆盖四个身份、手绘保存、疑问定位、本地纠错预览、医生终审、导出以及合成 CT 的异步肺野分割。这个用例不评估 Ours 精度。

~~~powershell
$env:PYTHON=(Resolve-Path .\.venv\Scripts\python.exe).Path
cd e2e
npm ci
npx playwright install chromium
npx playwright test --config collab-real.config.ts
npx playwright test --config collab.config.ts
~~~


## 前端修改记录

### 修改 1 · 身份选择与登录分开

已在本地实现，6 项协作流程测试通过。

- 在 `/collab` 先选身份。管理员用雪山，初学者用海岸，研究生用森林，终审医生用沙丘。
- 黑底圆角竖图，身份以白字常驻左下角。鼠标悬停时卡片抬起、随指针轻微倾斜并显示职责。手机竖屏按两行两列排列，直接显示职责。
- 点击卡片进入沿用该风景的登录页，可返回重选。点击「登录」才发起验证，实际权限以服务端账号为准。仅本机演练预填账号和密码。

## 身份页摄影

四张照片随前端本地加载，来源为 [Unsplash](https://unsplash.com/license)。

- 雪山 · [Ferdinand Rudolf Görnert](https://unsplash.com/photos/snow-capped-mountain-peak-at-sunrise-with-clouds-XAWdhhniXGI)
- 海岸 · [Ashe Walker](https://unsplash.com/photos/turquoise-ocean-waves-gently-crash-on-a-sandy-beach-ufQZAudnvcI)
- 林间小径 · [Winston Chen](https://unsplash.com/photos/sunlight-filters-through-the-lush-green-forest-path-v7vt1_5xCdM)
- 沙丘 · [John Murphey](https://unsplash.com/photos/the-sun-is-setting-over-the-sand-dunes-aduydv9jdu4)

# 智溯医影首轮协作后端交接

**交付范围为 B01–03，共 17 个接口。** 管理员派单，学生起稿、保存、框选提问并提交，研究生接收同一修订。[首轮前端](collab-round1.md)已接入。返修、医生签审、Agent 工具、训练和发布留到下一轮次。首轮提问仅保存在工作单内。

## 先启动带初稿的后端

Windows 已装好项目依赖时，可双击 [start_collab_v1.cmd](../scripts/start_collab_v1.cmd)。新环境在项目根目录打开 PowerShell，依次运行下面三条命令。

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt
.\.venv\Scripts\python.exe scripts\start_collab_v1.py
~~~

首次启动会建立一份独立的 16 × 16 × 16 合成影像、四个账号、一个项目、一张工作单和一份可编辑的空白初稿。随机口令只在首次启动的本机终端显示，请单独保管。不要使用模拟程序的通用口令。重启同一个实例会保留全部记录。数据在 Git 忽略的 `.run/collab-v1/` 下，与原单机库隔离。

| 启动参数 | 用途 |
|---|---|
| 默认 | 学生直接打开现成工作稿，先接登录、身份、工作单列表、详情和切片 |
| `--unassigned` | 另建测试库，从管理员建项目和派单开始，保留原来的联调记录 |
| `--instance 2` | 选择另一套持久化测试库。遗失口令或想重跑时用一个全新编号 |
| `--port 8093` | 改用其他本机端口。同一个库只开一个服务进程 |

使用 [接口文档](http://127.0.0.1:8092/docs) 即可独立试用。展开 POST /auth/login，输入账号和本地口令。将返回的 access_token 复制到页面的 Authorize。切换身份前先退出授权。会话有效期为 8 小时，服务端登出接口只撤销当前会话。

| 账号 | 首轮可做的事 |
|---|---|
| admin | 学生兼管理员。创建项目、派单，查看脱敏进度。未获派时不能看影像和批注 |
| student | 领取已分配的工作单，起稿、保存、提问、提交，查看本人已提交记录 |
| reviewer | 学生提交后从收件箱打开快照、切片和疑问。首轮只读 |
| doctor | 登录并查看已加入的项目。尚未送到终审，不能读取本例 |

## 前端切换

接口前缀为 `/api/collab/v1`。上面的合成库启动器监听 127.0.0.1:8092。后端已单独启动时，在另一个终端进入 `frontend` 目录，设置 `$env:COLLAB_API_TARGET='http://127.0.0.1:8092'` 后执行 `npm run dev`。`VITE_API_TARGET` 继续指向原单机工作台。访问 [协作标注](http://127.0.0.1:5173/collab)，使用启动器首次显示的口令登录。也可以按[首轮前端说明](collab-round1.md)一次启动前端和协作服务，两种启动方式任选其一。

工作单读写都使用 `Authorization: Bearer <access_token>`。类型见 [contracts.ts](../contracts/collab/v1/contracts.ts)，字段见 [OpenAPI](../contracts/collab/v1/openapi.json)。沿用[联调样例](../contracts/collab/v1/examples/first-round.json)的请求顺序，所有 ID、令牌、修订号及锁取实际回包值。

1. **管理员派单。** 用 GET /users 和 /datasets 找出成员和方法。建项目时可指定 manual_drawing 或数据集支持的整卷方法。用 GET /projects/{project_id}/cases?assigned=false 找出待派病例。同一项目中同一病例只能派一次，学生、研究生和医生分别指定。
2. **学生起稿。** GET /assignments 默认为本人待处理。只有 assigned 可 POST /runs。预置初稿已经是 annotating，直接读详情。手绘立即 ready，自动方法先返回 queued，按 run_id 轮询。缺少模型时会给出原因，失败后可改用手绘。
3. **保存时更新修订。** 读取冠状位 slice_index=7、label_value=1。在框 [3,4,5,6) 内用 manual_add 保存 AQEBAQ==，回读应增加 4 个像素。合法手绘只增加 revision。越界、增删重叠、涉及受保护标签时整笔拒绝。
4. **提问与提交。** POST /notes 绑定精确版本和 location.box，增加 lock_version。POST /transitions 使用 action=submit，把最新的修订和锁一起传给服务端。成功后状态为 in_review，学生只能查看。用 mine=false 查自己的历史任务。
5. **研究生复查。** 切换账号，读取收件箱中的 notes。使用提问当时的 label_version_id 和 view_revision 成对读取历史切片。若提问后又改了画稿，疑问版本和提交版本可能不同。两个版本都可以核对。研究生持有 in_review 工作单时 can_edit 为 true，可通过同一 /edits 接口逐片精修。每次保存追加修订，学生签名快照保持不变。送交医生时签署最新修订，之后研究生只读。医生可复核建议并签署当前修订。

统一平台另提供 /api/platform/v1/assignments/{id} 下的 surface、history、restore、preview、ask 和 export。预览与提问需要当前处理人和精确版本，恢复历史需编辑权限，导出只允许已终审的指定医生。视觉请求还要求管理员通过 /api/platform/v1/projects/{id}/vision 开启项目授权且当次 consent_external 为 true。合成演练的独立服务只挂载协作协议。

三视图沿用项目真实 RAS 显示方向。合成体上面的冠状位选区在轴位索引 10 和 11 对应显示行 8、列 3 和 4。模拟服务省略了方向翻转，切勿照抄它的正交坐标。切片索引从 0 开始，界面显示第 8 片。

每次新写入使用新的 request_id。网络重试复用原请求号和原始内容，回执保持不变。相同请求号碰到其他内容返回 409。收到旧回执时重新取详情，避免界面回退。过期锁与过期修订分别返回 STALE_ASSIGNMENT、STALE_REVISION。不要用新锁直接覆盖旧笔迹。

## 复验

~~~powershell
.\.venv\Scripts\python.exe scripts\check_collab_v1.py
.\.venv\Scripts\python.exe -m pytest -q backend\tests -k collab
~~~

第一个脚本用临时库启动两个先后运行的本机 Uvicorn 进程，验证并发提交、重启、跨账号接件、原框和 4 个像素。第二个命令还检查账号隔离、事务回滚、三视图以及在合成胸部 CT 上运行真实肺野阈值分割。缺权重的 Ours 仅验证不可用提示与手绘回退，脚本不会连接外部视觉服务。

## 数据隔离和部署边界

启动器只用于本机合成数据。旧单机工作台仍由原启动脚本和原数据库提供。数据库中一旦有协作用户，旧的演示接口会被拒绝，X-Demo-Role 不授予任何协作权限。已有影像若需联调，应先在独立、已授权的测试副本完成导入并备份，保持数据目录和数据库相匹配。

在服务停止的情况下，可在 backend 目录为指定测试副本设置 ZSYY_DATA_DIR 和 ZSYY_DB_PATH，执行 `python -m app.collab.seed user <登录名> <显示名> student --admin`。其他三种账号分别选 student、reviewer 和 doctor，省略 --admin，口令在服务器交互输入。用 `python -m uvicorn app.main:app --host 127.0.0.1 --port 8092` 启动一个进程。此路径使用同源代理。自动起稿在进程中执行，服务意外重启会将未完成任务标为失败，允许新请求重试。正式联网部署前还需部署 HTTPS，并按团队的数据访问和备份要求验收。

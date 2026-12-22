# 智溯医影 · 双人开发接口协议

**v1.0.0　｜　队长 A × 队员 1 B　｜　首轮联调稿**

> 第一轮只验收一件事。管理员分配一例，学生画完并框选提问，研究生在收件箱打开学生提交的同一版、同一张切片、同一个框。双方今天就可以分别动手。

## 01　两个人从哪里开始

| | 队长 A · 前端与 Agent 策略 | 队员 1 B · 后端与影像算法 |
|---|---|---|
| 先做 | A01–03 登录、派单、我的任务、编辑器、提交回执、研究生收件 | B01–03 身份、项目成员、派单、初稿与修订存储、框选疑问、提交事务 |
| 怎么独立做 | 用包内 `contracts.ts` 和模拟服务，先接 `/me`、`/assignments` 和详情 | 按 `openapi.json` 的第 1 轮写 FastAPI 路由，用 `examples/first-round.json` 对照请求和预期结果 |
| 尽量别改同一处 | `frontend/src/`，另负责新模块 `backend/app/collab_agent/strategy.py` 的工具决策和复核排序 | 新模块 `backend/app/collab/`，负责主路由注册、数据库迁移、授权、模型与实际像素操作 |
| 第一次合并 | 保留原三视图、手绘和版本 UI，只把数据源切回真实后端 | 先提供手绘路径。无权重时关闭对应模型入口并返回原因，不能阻塞手绘联调 |

**先接最小一组**　B 先在测试环境预置账号和已派单病例。A 用登录、身份、我的工作单、详情、读片五个接口完成只读联调。再接手绘起稿、保存、提问和提交。详细字段在“接口速查”中按路径搜索。

**交接顺序**　B 补齐项目、成员和派单接口时，A 同步做管理页。然后一起对照下文第 4 节核对一次提交。首轮通过后再做返修和终审。其余轮次是预留协议，第一轮无需全部实现。

本稿以本机 `2b01c82` 为核对基线。新增前缀 `/api/collab/v1`，这些路由待接入正式平台。现有 `/api/admin` 和 `contracts/imaging-review/v2` 留给原单机流程。包内只含协议、类型、合成样例和联调程序。

## 02　先用模拟病例把页面跑起来

把压缩包完整解压，在该目录打开 PowerShell。Python 3.10 及以上即可，无需安装依赖。以下命令也可用 `python` 替代 `py -3`。

~~~powershell
py -3 check.py
py -3 mock_server.py
~~~

第一条启动临时实例，跑完两条路径自动退出。第二条启动空白服务，保持窗口打开。前端开发时把协作接口前缀设为 `http://127.0.0.1:8091/api/collab/v1`。服务只返回 JSON，界面仍由平台前端提供。允许本机 localhost 或 127.0.0.1 的 HTTP 开发端口访问。

| 想先做哪页 | 如何准备 |
|---|---|
| 管理员派单、学生工作台 | 空白实例用 `admin` 登录，建项目后派单。切换 `student` 查看收件。按第 4 节操作 |
| 研究生收件、学生已提交页 | 保持刚启动的空白服务，另开终端在同一目录运行 `py -3 check.py --seed`。使用 `reviewer` 登录，或用 `student` 查 `mine=false` |
| 从头再来 | Ctrl+C 停止后重启，内存清空。演示只有一个项目、一个病例，不能重复灌入 |

**模拟账号**　`admin` 是学生兼管理员，`student` 是获派学生，`reviewer` 是研究生，`doctor` 是终审医生。四个模拟口令均为 `demo-only`。真实环境由 B 从服务器创建账号，不导入这些口令。用不同浏览器上下文测试身份切换。

### 队长可直接复制的调用

~~~typescript
import type { Session, AssignmentList } from "./contracts"

const api = "http://127.0.0.1:8091/api/collab/v1"
const login = await fetch(api + "/auth/login", {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username: "reviewer", password: "demo-only" })
})
if (!login.ok) throw new Error((await login.json()).detail)
const session: Session = await login.json()
const inbox = await fetch(api + "/assignments?mine=true", {
  headers: { Authorization: "Bearer " + session.access_token }
})
if (!inbox.ok) throw new Error((await inbox.json()).detail)
const { items }: AssignmentList = await inbox.json()
// 预填后 items[0].notes[0].location 可直接交给三视图定位。
~~~

`contracts.ts` 同时导出 `Operations`。例如 `Operations["edit"]["body"]` 约束保存请求，`Operations["edit"]["response"]` 约束返回的工作单。正式环境仅切换服务地址和登录凭据。模拟服务为 16³ 几何体，Ours 分支只放入预设掩码，无法衡量分割精度。第 2–4 轮专用路由在模拟服务返回 `503 NOT_MOCKED`。

## 03　共用规则

### 身份和可见范围

- 采用服务端会话，登录返回 `access_token` 和 `user`。后续请求带 `Authorization: Bearer <access_token>`，登出废止会话。正式部署使用 HTTPS，令牌留在内存。登录过期提示重新登录，保留未提交笔迹供本人核对。
- 服务端从会话读取 `user_id / role / is_admin`。不采信前端身份、`X-Demo-Role` 或请求体自报操作者。`is_admin` 是附加管理权限，不自动获得阅片、终审、导出或训练权。旧演示入口在协作部署须隔离或统一鉴权。
- 项目有成员清单，管理员从中为每例指定三位不同的参与者。学生不能自领。`(project_id, case_id)` 只保留一张有效工作单。管理员可看派单进度，未参与时隐藏批注、影像、快照和位置。未分配给本人的影像、历史、文件与 Agent 资料均受相同检查。
- `GET /assignments` 默认 `mine=true`，仅返回当前待我处理的工作单。`mine=false` 返回本人可见的全部状态，含已提交记录。管理员用 `mine=false&project_id=…` 看进度。空列表固定 `{"items":[]}`。待起稿入口仅对 assigned 状态的获派学生显示。交接和编辑按钮依据 `allowed_actions` 和 `can_edit`，服务器再次检查。
- 普通账号只能读取本人有权处理或已交接给本人的版本。研究生在首次提交后拿到影像，医生在送审后拿到影像。学生提交后仍能看本人快照、返修要求、已发布讲解和获准展示的对照版，不能读取上级私有草稿。无权访问的对象可统一返回 404。

### 标识符各管什么

| 字段 | 类型 | 双方约定 |
|---|---|---|
| `project_id` | string | 一组成员、规范、方法与权限的边界 |
| `dataset_id / task_id / case_id` | string | 影像集合、原平台影像任务及类别字典、具体样本。三者由后端校验，工作单路径中无需重复提交 |
| `assignment_id` | string | 某项目中一例的协作工作单。跨角色流转、重开都沿用该编号 |
| `label_version_id / revision` | 正整数 / 非负整数 | 原影像版本与像素修订号。二者共同指向一份精确掩码，初稿修订为 0。新建前 `version=null` |
| `snapshot_id` | string | 服务端冻结的交接记录，含版本、父快照、操作者、阶段、时间。可同一掩码多次交接 |
| `lock_version` | 非负整数 | 工作单并发锁。派单从 0 开始，起稿完成、增批注、发布、交接、重开时递增。仅改像素递增 `revision` |
| `request_id` | string | 每次写操作新建唯一 ID，推荐复用 `newRequestId()`。超时重发使用同一 ID 及原请求体 |
| `settings_revision` | 非负整数 | 项目配置单独加锁，不与影像修订混用 |

### 写入和失败

传输 UTF-8 JSON，字段使用 snake_case，时间为带时区的 ISO 8601，响应成功统一 200。任务受理后读 `status`，不能把受理当完成。路径参数必传，表内查询名后的 `?` 代表可省略。无值仅在声明可空时传 null。请求不带未声明字段。

写掩码、提问、交接和预览都带 `expected_lock_version`、`label_version_id`、`expected_revision`，起稿只带工作单锁和方法。每次成功用回包更新状态，异步起稿在 `ready` 后重新 GET 详情。先校验会话与资源可见性，再查幂等回执，最后检查处理人、版本和动作。相同用户、相同请求号及内容复用原回执，异内容返回冲突。并发检查、掩码落库、冻结快照与交接按操作在同一事务完成。收到旧回执时不让页面倒退，必要时重新拉取详情。

| 状态码与示例 | 前端处理 |
|---|---|
| 401 `UNAUTHENTICATED` | 重新登录 |
| 403 `FORBIDDEN` / 404 `NOT_FOUND` | 停止写入并刷新权限或列表 |
| 409 `STALE_ASSIGNMENT` / `STALE_REVISION` | 保留本地笔迹，读取当前锁、版本和差异，让用户决定重做。禁止静默覆盖 |
| 409 `CASE_ASSIGNED` / `IDEMPOTENCY_MISMATCH` / `INVALID_STATE` | 刷新派单或状态，检查是否重用了请求号 |
| 410 `PREVIEW_EXPIRED` | 复用原框重新预览 |
| 422 `INVALID_REGION` / `PROTECTED_LABEL` / `NO_CHANGE` | 保留本次选择，解释越界、标签保护或没有变化 |
| 503 `MODEL_UNAVAILABLE` / `NOT_MOCKED` | 保留手绘入口。后者只用于未模拟的路由 |

~~~json
{"code":"STALE_REVISION","detail":"请重新读取掩码","request_id":"edit-stale","current_revision":1}
~~~

## 04　首轮验收只走这条线

全部路径省略公共前缀。可以直接在 `examples/first-round.json` 按顺序查看请求和完整回包。示例令牌为占位符，登录时用本次真实返回的令牌。以下用空白手绘起稿，避免互相等模型。

| 操作者 | 请求 | 应看到的变化 |
|---|---|---|
| 管理员 | `GET /users`、`GET /datasets`，再 `POST /projects` | 项目 `p1` 绑定三名成员和一个影像任务 |
| 管理员 | `GET /projects/p1/cases?assigned=false`，再 `POST /projects/p1/assignments` | `a1` 归 student，锁 0。已分配病例从待派列表消失 |
| 学生 | `GET /assignments?mine=true`，`POST /assignments/a1/runs` | 空白或配置方法二选一。`GET /assignments/a1/runs/run1` 就绪后读详情，版本 101、修订 0、锁 1 |
| 学生 | `GET /assignments/a1/frame?plane=coronal&slice_index=7&label_value=1`，再请求 `/edits` | 冠状位第 8 片，补 4 像素。修订 1、锁 1，重进仍在这里 |
| 学生 | `POST /assignments/a1/notes` | 问题绑定 101 r1 和矩形，锁 2。疑问只留给上级，未调用 Agent |
| 学生 | `POST /assignments/a1/transitions` | `in_review`，锁 3，`owner_id=reviewer`，学生变只读。刷新“已提交”仍可查 |
| 研究生 | `GET /assignments?mine=true`，再读 `/assignments/a1` 与对应历史切片 | `notes[0].location` 与原框一致，`snapshots` 最后一项绑定 101 r1 |

### 首轮请求体速查

**admin**　`POST /projects`

~~~json
{
  "request_id": "p-1",
  "name": "影像协作练习",
  "dataset_id": "ds-demo",
  "task_id": "task-demo",
  "method_id": "ours_medsam2_bijros",
  "member_ids": [
    "student",
    "reviewer",
    "doctor"
  ]
}
~~~

**admin**　`POST /projects/p1/assignments`

~~~json
{
  "request_id": "a-1",
  "case_id": "case-demo",
  "student_id": "student",
  "reviewer_id": "reviewer",
  "doctor_id": "doctor"
}
~~~

**student**　`POST /assignments/a1/runs`

~~~json
{
  "request_id": "start-1",
  "expected_lock_version": 0,
  "method_id": "manual_drawing"
}
~~~

**student**　`POST /assignments/a1/edits`

~~~json
{
  "label_version_id": 101,
  "expected_revision": 0,
  "expected_lock_version": 1,
  "plane": "coronal",
  "slice_index": 7,
  "label_value": 1,
  "request_id": "edit-1",
  "manual_add": {
    "bbox": [
      3,
      4,
      5,
      6
    ],
    "mask": "AQEBAQ=="
  }
}
~~~

**student**　`POST /assignments/a1/notes`

~~~json
{
  "label_version_id": 101,
  "expected_revision": 1,
  "expected_lock_version": 1,
  "request_id": "note-1",
  "kind": "question",
  "location": {
    "plane": "coronal",
    "slice_index": 7,
    "label_value": 1,
    "box": [
      3,
      4,
      5,
      6
    ]
  },
  "body": "这里的边界应该保留吗？"
}
~~~

**student**　`POST /assignments/a1/transitions`

~~~json
{
  "label_version_id": 101,
  "expected_revision": 1,
  "expected_lock_version": 2,
  "request_id": "submit-1",
  "action": "submit",
  "active_seconds": 18
}
~~~


**真实联调通过标准**　浏览器 1 提交后关闭，浏览器 2 登录研究生号，从收件箱进入并看到 4 个新增像素和原疑问。重复提交只出现一条记录。学生旧页面再次保存被拒绝。服务重启后记录仍在。持久化和多浏览器验收由正式后端执行，模拟程序仅测内存内交互。

## 05　影像与框选怎么对齐

1. `plane` 取 `axial / sagittal / coronal`。`slice_index` 从 0 开始，界面显示加 1。`label_value` 用当前任务字典中的正整数。“全部标签”仅显示，读片时传有效类别和 `include_labels=true`，写入前必须选定一个目标类别。
2. `box` 与 `bbox` 都是显示方向下未缩放的图像像素 `[x0,y0,x1,y1)`。左上为原点，x 向右、y 向下。`0 ≤ x0 < x1 ≤ width`，y 同理。疑问用 `location.box`，手绘补丁用 `bbox`。框选先逆变换屏幕平移、缩放和物理间距。三视图回跳时以原切面为主，其他切面通过同一体素定位。
3. `spacing=[行间距,列间距]`，单位毫米。`orientation` 以服务端返回的四边标记为准。影像、掩码、选区均沿用已有 `extract_slice` 方向，前端不二次旋转。不固定体积、像素间距和标签集合。读取历史片时 `label_version_id` 与 `view_revision` 成对传递，省略时读取当前被授权的版本。
4. `image` 为灰度 uint8，`mask` 和 `protected_mask` 为 0/1，每个像素 1 字节，逐行排列后 Base64。`label_layers` 按标签值字符串分层，每 8 个像素低位在前打包后 Base64。画笔补丁与候选局部掩码按框逐行 0/1 编码，长度为框宽 × 高。示例 `AQEBAQ==` 解码为四个 1。`manual_add` 和 `manual_remove` 至少有一项，不可交叠。
5. 传给后端的每次修改都检查有效框、掩码大小、版本、类别保护和返修白名单。若任一像素违规，整次拒绝。三视图切片、3D 和缩略图共享已保存修订。切换病例、标签或版本时清掉不匹配的预览和过期请求，保留当前版本可恢复的位置。

## 06　第二轮交接状态

`/transitions` 是唯一的审核流转写入口。起稿 `/runs` 成功后进入初标。研究生和医生接件时以提交快照为底稿，后续编辑追加修订，交接记录不随之变化。若复制新版本，必须记录父快照并回传新的 `version`。

| 当前状态 | 谁执行什么 | 结果和下一位 |
|---|---|---|
| `assigned` | 学生起稿，手绘或项目已配置且兼容的方法 | `annotating`，学生。起稿失败仍待起稿，可改手绘 |
| `annotating` | 学生 `submit` | `in_review`，研究生。冻结学生稿 |
| `in_review` | 研究生标为 `dispute` 的批注，执行 `escalate` | 保留争议供医生裁决，工作单仍由研究生处理，可继续纠正或退回其他位置 |
| `in_review` | 研究生 `return_student` | `revision_requested`，学生。必须提供退回原因及非空 `note_ids` |
| `revision_requested` | 学生 `resubmit` | `in_review`，研究生。仅指定位置可修改，再次冻结学生稿 |
| `in_review` | 研究生 `send_doctor` | `in_final`，医生。冻结复核稿，附待裁决争议 |
| `in_final` | 医生 `return_reviewer` | `in_review`，研究生。含退回原因及定位批注 |
| `in_final` | 医生 `finalize` | `finalized`，无当前处理人。未裁决争议禁止签字。冻结终稿并归档 |
| `finalized` | 原终审医生 `reopen`，附原因 | `in_final`，原医生。撤销本次归档效力，保留历史。暂停依赖该终稿的训练与权重 |

- `can_edit=false` 一律只读。为 true 时，普通编辑 `write_regions=[]` 表示当前任务允许的全部区域。局部返修必须返回非空列表，只能修改对应切面、片号、类别及框内像素的并集。列表缺失或为空时返修锁定。禁止通过换轴、撤销或候选写入绕开。
- `return_student / return_reviewer` 引用本单的 `return` 批注。`escalate` 引用本单 `dispute`。医生用 `resolution` 加 `reply_to` 回应争议，后端标记原争议已解决。研究生可直改、改后写讲解、局部退回、保留争议。发布讲解不改像素。
- 学生用 `question`，研究生和医生可新增 `correction / explanation / risk` 等批注。每项记录定位与当时版本。草稿对学生不可见，下一位处理人能看到交接所需意见。发布前由研究生或医生确认 `body`，只有 `published && confirmed_error` 才进入错题档案。需要对比时指定前后快照，普通差异不自动算错。
- 事件记录服务器确认的操作者、时间、来源与版本。`active_seconds` 是本次交接前有效操作秒数，页面隐藏或闲置时暂停，由服务端做范围校验，不能替代审计时间。导出按授权和签字版本生成，下载时再检查有效性。

## 07　第三轮 Agent 的两人分界

**入口由队长负责。** 仅在用户主动发消息时调用 `POST /assignments/{assignment_id}/agent/messages`。对话按用户、角色、工作单隔离。队员 1 从会话、项目、工作单补齐角色、数据集、月龄、标签名称与上下文。客户端的框是位置提示，不能据此默认整框增删。

| 顺序 | 责任人 | 数据交接 |
|---|---|---|
| 1 | B | 校验 `Ask` 的权限、版本、当前片、目标类别和单次授权。准备 `AgentInput`，包括疑问、真实修改、邻片信号、可引用资料和可用工具 |
| 2 | A | `plan(context: AgentInput) → AgentPlan`，给出排序、拟调用的工具和区域。证据不足可返回空步骤及澄清问题 |
| 3 | B | 逐步校验工具白名单和切片范围，执行本地取片、候选、检索或视觉调用。返回 `ToolResults`，记录真实像素数及执行回执 |
| 4 | A | `compose(context, plan, results) → Narrative`，对不同角色说明依据、建议和不确定位置，输出讲解草稿 |
| 5 | B | 将说明与真实回执、候选、来源合为 `Reply`。A 在界面展示改前改后及勾选项，用户点接受才调用 `/previews/accept` |

两个函数归 A，在 `backend/app/collab_agent/strategy.py` 内实现，参数和返回值用与同名 JSON Schema 一致的字典。B 负责 Pydantic 校验与调用，不直接改 A 的策略。先用 `examples/agent.json` 的同一份输入独立开发，字段定义见 `openapi.json → components.schemas`。工具名称仅允许 `locate / compare / evidence / quality / preview / teaching / explain`。

- A 的排序把已提争议、学生疑问、算法信号分开，保留定位和来源。B 只检索同项目可见规范及已发布批注。助手没有 GT、终审、发布教学、训练及自动保存权限。
- 默认本地。仅当项目允许、操作者有权、`mode=vision` 且 `consent_external=true` 时才能进行本次外部请求。需先向用户说明实际发送的视图和文字，发送后重置授权。未授权请求不得外发。外部服务失败明确标明失败或本地回退。病人标识、原始影像正文及密钥不进入日志。
- 建议文字与像素回执分别呈现。`no_change` 时解释原因，禁止显示“已修改”。像素数为候选变化量。预览绑定操作者、工作单、当前版、框和类别。`region_ids` 仅允许本人本次预览的可选区域，冲突像素不可应用。拒绝时本地丢弃，接受后重读当前修订。`restore` 仅能恢复本阶段获准范围，并追加新修订。
- 框内局部删除、跨层延伸和清空整框属于不同意图。无法可靠定位时先询问，不能擅自扩大范围。学生问答以解释和定位为主，研究生看差异与教学，医生看争议和风险。

## 08　第四轮权重与下一例

项目先允许人工标注与已兼容的整例分割方法。训练默认关闭。`PATCH /settings` 指定模型、规范版本及授权开关，后端保管所有模型密钥。月龄字段按实际模型校验，本版儿童 Ours 对接沿用 6–24 整月，且还要检查 T1、年龄组、字典、权重和任务兼容性。未知月龄不猜测，不妨碍手绘。

1. 项目已授权开启增量学习时，医生签字成功后由 B 幂等排队。另提供 `POST /learning/jobs` 给已授权管理员补发失败任务。必须绑定生效的 `snapshot_id`、确切 `source_version` 与上游 `base_weight_id`。不能只看旧版 `completed`。
2. 同项目、年龄组串行，一份有效签字只允许一次有效训练。按源样本防重复计入，重开后重新签字须核查旧权重谱系。状态依次为 `queued → running → validating → ready`，失败进入 `failed / rejected`。验证记录包含策略版本、结论与报告编号。
3. 第一版将“训练结束”和“可以使用”分开。验证通过后授权管理员 `publish`，校验当前生效权重仍是 `expected_weight_id`。权重按项目、年龄组、代次管理。若指定 `next_assignment_id`，仅为同项目、同年龄组、尚未起稿且已派单的下一例创建初稿，并记录实际 `weight_id`。不覆盖已有草稿，不自动领取新病例。
4. 失败保留旧权重与已签字成果。`rollback` 回到最近有效父权重。签字撤销使对应源和后代暂停生效，记录受影响任务，病例历史保留。样本、标签清单和权重按权限单独导出。

## 09　接口索引

共用前缀 `/api/collab/v1`。先接第 1 轮，后续只按当前轮次加功能。请求和响应字段以 `openapi.json` 为准，角色、阶段、并发和联调行为以本文为准。协议变化先改定义、示例和类型，再由两人一起切换。v1 内只加可选字段，改名、删字段或改含义另开版本。

### 第1轮 · 学生提交 → 研究生接件

| 接口 | 请求体 → 成功响应 | 用途和权限 |
|---|---|---|
| `POST /auth/login` | `Login` → `Session` | 登录 · 公开，仅此接口免令牌 |
| `GET /me` | `—` → `User` | 恢复身份 · 本人 |
| `POST /auth/logout` | `—` → `Ok` | 退出并废止会话 · 本人 |
| `GET /users` | `—` → `UserList` | 选择项目成员 · 管理员 |
| `GET /datasets` | `—` → `DatasetList` | 查看数据集、任务、类别和方法 · 管理员；成员仅限已加入项目 |
| `POST /projects` | `NewProject` → `Project` | 建项目并指定成员 · 管理员 |
| `GET /projects` | `—` → `ProjectList` | 项目列表 · 管理员或项目成员 |
| `GET /projects/{project_id}/cases` 查询 `assigned?` | `—` → `SampleList` | 按分配状态选病例 · 管理员 |
| `POST /projects/{project_id}/assignments` | `Assign` → `Assignment` | 一例指定一名学生、一名研究生、一名医生 · 管理员 |
| `GET /assignments` 查询 `project_id?`、`state?`、`mine?` | `—` → `AssignmentList` | 我的工作单 · 本人；管理员可看进度 |
| `GET /assignments/{assignment_id}` | `—` → `Assignment` | 读取版本、疑问和可用操作 · 工作单参与人 |
| `POST /assignments/{assignment_id}/runs` | `Start` → `Run` | 生成初稿或新建空白版本 · 获派学生 |
| `GET /assignments/{assignment_id}/runs/{run_id}` | `—` → `Run` | 轮询初稿进度 · 工作单参与人 |
| `GET /assignments/{assignment_id}/frame` 查询 `plane`、`slice_index`、`label_value`、`label_version_id?`、`view_revision?`、`include_labels?` | `—` → `Frame` | 读取当前或历史切片 · 工作单参与人 |
| `POST /assignments/{assignment_id}/edits` | `ManualEdit` → `Assignment` | 保存手绘增删 · 当前处理人 |
| `POST /assignments/{assignment_id}/notes` | `NewNote` → `Assignment` | 新增框选疑问或复核批注 · 当前处理人 |
| `POST /assignments/{assignment_id}/transitions` | `Transition` → `Assignment` | 交接工作单，首轮仅 submit · 当前处理人；重开限原终审医生 |

### 第2轮 · 返修、裁决、学习反馈

| 接口 | 请求体 → 成功响应 | 用途和权限 |
|---|---|---|
| `GET /assignments/{assignment_id}/events` | `—` → `EventList` | 查询操作记录及有效用时 · 按可见范围 |
| `GET /assignments/{assignment_id}/diff` 查询 `plane`、`slice_index`、`label_value`、`from_snapshot_id`、`to_snapshot_id` | `—` → `Diff` | 两版逐片比较 · 按快照可见范围 |
| `POST /assignments/{assignment_id}/notes/{note_id}/publish` | `Publish` → `Assignment` | 教师审核并发布讲解 · 当前研究生或医生 |
| `GET /me/feedback` 查询 `assignment_id?`、`label_value?`、`confirmed_error?` | `—` → `NoteList` | 读取反馈和已确认错误 · 学生本人 |
| `GET /projects/{project_id}/archive` | `—` → `ArchiveItemList` | 已生效的签字版本清单 · 项目授权管理员或终审医生 |
| `POST /projects/{project_id}/exports` | `Export` → `FileTicket` | 创建导出任务 · 有导出授权的管理员或终审医生 |
| `GET /projects/{project_id}/exports/{export_id}` | `—` → `FileTicket` | 查看导出状态 · 已授权的发起人 |
| `GET /projects/{project_id}/exports/{export_id}/file` | `—` → `BINARY` | 下载 ZIP · 已授权的发起人 |

### 第3轮 · 按需调用 Agent

| 接口 | 请求体 → 成功响应 | 用途和权限 |
|---|---|---|
| `GET /assignments/{assignment_id}/agent/messages` | `—` → `Conversation` | 恢复本人的对话 · 同一用户、角色、工作单 |
| `POST /assignments/{assignment_id}/agent/messages` | `Ask` → `Reply` | 主动问答、工具调用或预览 · 有该版本阅读权限的参与人 |
| `POST /assignments/{assignment_id}/previews/accept` | `Accept` → `Assignment` | 确认选中区域并写入 · 当前处理人 |
| `POST /assignments/{assignment_id}/restore` | `Restore` → `Assignment` | 撤销到本阶段历史修订，追加新修订 · 当前处理人 |
| `POST /assignments/{assignment_id}/evidence` | `EvidenceQuery` → `SourceList` | 检索项目规范与获准批注 · 工作单参与人 |
| `POST /projects/{project_id}/protocols` | `Protocol` → `Source` | 录入规范并生成引用版本 · 管理员 |

### 第4轮 · 增量学习与权重发布

| 接口 | 请求体 → 成功响应 | 用途和权限 |
|---|---|---|
| `PATCH /projects/{project_id}/settings` | `Settings` → `Project` | 更新项目配置 · 管理员 |
| `PATCH /projects/{project_id}/cases/{case_id}/age` | `Age` → `Sample` | 补录婴幼儿项目月龄 · 管理员 |
| `POST /projects/{project_id}/learning/jobs` | `Learn` → `Job` | 创建训练任务 · 获项目授权的管理员 |
| `GET /projects/{project_id}/learning/jobs` | `—` → `JobList` | 查询训练与验证状态 · 管理员、项目医生 |
| `GET /projects/{project_id}/weights` | `—` → `WeightList` | 查询权重代次及生效状态 · 管理员、项目医生 |
| `POST /projects/{project_id}/learning/jobs/{job_id}/release` | `Release` → `Job` | 发布或回滚权重 · 获项目授权的管理员 |


## 10　给队员 1 的验收清单

| 对应任务 | 两人一起验证 |
|---|---|
| A01–03 / B01–03 | 换账号能看对任务，手绘和自动起稿都能提交，续画不丢，研究生定位正确。双击只生成一次交接，非成员不能下载 |
| A04–06 / B04–06 | 同例直改、局部退回、争议裁决可以组合。返修框外写入被拒，医生终稿可重开。学生只能看到已发布意见 |
| A07–09 / B07–09 | 用户不提问时不自动发送。相同框可定位到同一片。候选为零、预览过期、模型离线均可继续手绘。讲解草稿经人工确认才发布 |
| A10–12 / B10–12 | 未终审、重复提交或已撤销的终稿不能触发有效训练。新权重可追溯和回滚。两机一致、备份可恢复，三视图、3D、全标签配色、档案页无回归 |

**原项目对照位置**　前端 `frontend/src/lib/api.ts`、`imaging.ts`、`sliceDisplay.ts`、`volumeLabels.ts`。后端 `backend/app/main.py`、`imaging_routes.py`、`imaging_workspace.py`、`ours_learning.py`。B 在协作路由鉴权后复用原有读片、保存、整例计算、预览能力。A 用独立的协作客户端适配现有组件。保留原任务、原影像版本、旧记录及原多方法入口。

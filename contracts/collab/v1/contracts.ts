// 智溯医影 v1.0.0 · 与 openapi.json 同源。该文件只声明类型。
export type BINARY = Blob;
export type Role = "student" | "reviewer" | "doctor";
export type State = "assigned" | "annotating" | "in_review" | "revision_requested" | "in_final" | "finalized";
export type Action = "submit" | "return_student" | "resubmit" | "escalate" | "send_doctor" | "return_reviewer" | "finalize" | "reopen";
export type Plane = "axial" | "sagittal" | "coronal";
export type Intent = "add" | "remove" | "reshape";
export type Tool = "locate" | "compare" | "evidence" | "quality" | "preview" | "teaching" | "explain";
export type NoteKind = "question" | "correction" | "explanation" | "return" | "dispute" | "resolution" | "risk";
export type JobState = "queued" | "running" | "validating" | "ready" | "published" | "rejected" | "failed" | "revoked";
export type Box = [number, number, number, number];
export type Labels = Record<string, string>;
export type Timestamp = string;
export type Months = number;
export type Message = string;
export type Error = {
  code: string;
  detail: string;
  request_id: string;
  current_lock_version?: number;
  current_revision?: number;
};
export type User = {
  user_id: string;
  display_name: string;
  role: Role;
  is_admin: boolean;
};
export type Login = {
  username: string;
  password: string;
};
export type Session = {
  access_token: string;
  user: User;
  expires_at: Timestamp;
};
export type Ok = {
  ok: boolean;
};
export type Ref = {
  label_version_id: number;
  revision: number;
};
export type Location = {
  plane: Plane;
  slice_index: number;
  label_value: number;
};
export type Region = {
  plane: Plane;
  slice_index: number;
  label_value: number;
  box: Box;
};
export type Dataset = {
  dataset_id: string;
  name: string;
  task_id: string;
  labels: Labels;
  methods: Array<Method>;
};
export type Method = {
  method_id: string;
  name: string;
  available: boolean;
  reason: string;
};
export type Sample = {
  case_id: string;
  display_name: string;
  assigned: boolean;
  age_months: Months | null;
  sequence: string;
};
export type NewProject = {
  request_id: string;
  name: string;
  dataset_id: string;
  task_id: string;
  method_id: string;
  member_ids: Array<string>;
};
export type Project = {
  project_id: string;
  name: string;
  dataset_id: string;
  task_id: string;
  method_id: string;
  member_ids: Array<string>;
  settings_revision: number;
  learning_enabled: boolean;
  external_allowed: boolean;
  protocol_version: string | null;
};
export type Assign = {
  request_id: string;
  case_id: string;
  student_id: string;
  reviewer_id: string;
  doctor_id: string;
};
export type Start = {
  request_id: string;
  expected_lock_version: number;
  method_id: string;
};
export type Run = {
  run_id: string;
  status: "queued" | "running" | "ready" | "failed";
  reason: string;
  assignment_id: string;
  version: Ref | null;
  weight_id?: string;
  generation?: number;
};
export type Snapshot = {
  snapshot_id: string;
  version: Ref;
  stage: "initial" | "student" | "reviewer" | "doctor" | "return" | "dispute";
  actor_id: string;
  created_at: Timestamp;
  parent_snapshot_id: string | null;
  valid: boolean;
  active_seconds: number;
};
export type Note = {
  assignment_id: string;
  note_id: string;
  kind: NoteKind;
  author_id: string;
  version: Ref;
  location: Region;
  body: string;
  created_at: Timestamp;
  resolved: boolean;
  published: boolean;
  confirmed_error: boolean;
  reply_to: string | null;
  before_snapshot_id?: string;
  after_snapshot_id?: string;
};
export type Assignment = {
  assignment_id: string;
  project_id: string;
  task_id: string;
  case_id: string;
  student_id: string;
  reviewer_id: string;
  doctor_id: string;
  state: State;
  owner_id: string | null;
  lock_version: number;
  version: Ref | null;
  method_id: string | null;
  allowed_actions: Array<Action>;
  can_edit: boolean;
  write_regions: Array<Region>;
  notes: Array<Note>;
  snapshots: Array<Snapshot>;
  resume: Location | null;
};
export type Transition = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  action: Action;
  reason?: string;
  location?: Region;
  note_ids?: Array<string>;
  active_seconds?: number;
};
export type NewNote = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  kind: NoteKind;
  location: Region;
  body: string;
  reply_to?: string;
};
export type Publish = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  confirmed_error: boolean;
  body: string;
  before_snapshot_id?: string;
  after_snapshot_id?: string;
};
export type Patch = {
  bbox: Box;
  mask: string;
};
export type ManualEdit = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  plane: Plane;
  slice_index: number;
  label_value: number;
  manual_add?: Patch;
  manual_remove?: Patch;
};
export type Edge = {
  letter: string;
  zh: string;
};
export type Orientation = {
  top: Edge;
  bottom: Edge;
  left: Edge;
  right: Edge;
};
export type Frame = {
  plane: Plane;
  slice_index: number;
  label_value: number;
  label_version_id: number;
  revision: number;
  width: number;
  height: number;
  total: number;
  image: string;
  mask: string;
  protected_mask: string;
  orientation: Orientation;
  spacing: [number, number];
  label_layers?: Labels;
};
export type Event = {
  event_id: string;
  actor_id: string;
  event: string;
  version: Ref | null;
  at: Timestamp;
  location?: Region;
  reason?: string;
  active_seconds?: number;
};
export type Diff = {
  before: Ref;
  after: Ref;
  plane: Plane;
  slice_index: number;
  label_value: number;
  width: number;
  height: number;
  added_pixels: number;
  removed_pixels: number;
  add_mask: string;
  remove_mask: string;
};
export type ArchiveItem = {
  assignment_id: string;
  snapshot_id: string;
  version: Ref;
  confirmed_at: Timestamp;
  case_id: string;
  task_id: string;
  mask_sha256: string;
};
export type Source = {
  source_id: string;
  title: string;
  locator: string;
  excerpt: string;
  source_type: "protocol" | "published_note" | "image_measurement";
};
export type Candidate = {
  region_id: string;
  bbox: Box;
  action: Intent;
  status: "suggested" | "uncertain" | "blocked";
  reason: string;
  add_mask: string;
  remove_mask: string;
  conflict_mask: string;
  added_pixels: number;
  removed_pixels: number;
  evidence_ids: Array<string>;
};
export type Preview = {
  preview_id: string;
  base_revision: number;
  regions: Array<Candidate>;
  expires_at: Timestamp;
  reason: string;
};
export type Receipt = {
  tool: Tool;
  status: "succeeded" | "no_change" | "blocked" | "failed" | "skipped";
  mode: "local" | "vision";
  external_sent: boolean;
  added_pixels: number;
  removed_pixels: number;
  reason: string;
};
export type Focus = {
  location: Region;
  reason: string;
  source_ids: Array<string>;
};
export type Ask = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  message: Message;
  plane: Plane;
  slice_index: number;
  label_value: number;
  mode: "local" | "vision";
  consent_external: boolean;
  box?: Box;
  intent?: Intent;
  compare_to?: Ref;
  conversation_id?: string;
};
export type Reply = {
  conversation_id: string;
  request_id: string;
  answer: string;
  focus: Array<Focus>;
  sources: Array<Source>;
  receipts: Array<Receipt>;
  preview: Preview | null;
  teaching_draft: string | null;
};
export type Accept = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  preview_id: string;
  region_ids: Array<string>;
};
export type Restore = {
  request_id: string;
  expected_lock_version: number;
  label_version_id: number;
  expected_revision: number;
  restore_revision: number;
  reason: string;
};
export type EvidenceQuery = {
  request_id: string;
  query: Message;
  limit: number;
};
export type Signal = {
  signal_id: string;
  kind: "question" | "dispute" | "changed" | "neighbor" | "conflict";
  location: Region;
  description: string;
  source_ids: Array<string>;
};
export type AgentInput = {
  assignment_id: string;
  version: Ref;
  role: Role;
  target_name: string;
  dataset_id: string;
  modality: string;
  age_months: Months | null;
  request: Ask;
  signals: Array<Signal>;
  sources: Array<Source>;
  allowed_tools: Array<Tool>;
  history: Array<Turn>;
};
export type Turn = {
  message: string;
  answer: string;
};
export type Conversation = {
  conversation_id: string | null;
  items: Array<Turn>;
};
export type Step = {
  tool: Tool;
  signal_ids: Array<string>;
  reason: string;
  intent?: Intent;
  location?: Region;
};
export type AgentPlan = {
  steps: Array<Step>;
  ranked_signal_ids: Array<string>;
  clarification: string | null;
};
export type ToolResults = {
  receipts: Array<Receipt>;
  sources: Array<Source>;
  preview: Preview | null;
  model_reply: string | null;
};
export type Narrative = {
  answer: string;
  focus: Array<Focus>;
  teaching_draft: string | null;
};
export type Settings = {
  request_id: string;
  expected_settings_revision: number;
  learning_enabled: boolean;
  external_allowed: boolean;
  method_id: string;
  protocol_version: string | null;
};
export type Protocol = {
  request_id: string;
  title: string;
  body: string;
};
export type Age = {
  request_id: string;
  age_months: number;
};
export type Learn = {
  request_id: string;
  assignment_id: string;
  snapshot_id: string;
  base_weight_id: string;
  next_assignment_id?: string;
};
export type Job = {
  job_id: string;
  project_id: string;
  age_group: string;
  assignment_id: string;
  snapshot_id: string;
  source_version: Ref;
  base_weight_id: string;
  candidate_weight_id: string | null;
  status: JobState;
  reason: string;
  next_assignment_id: string | null;
  next_run_id: string | null;
  validation: Validation | null;
};
export type Validation = {
  passed: boolean;
  policy_version: string;
  report_id: string;
  summary: string;
};
export type Release = {
  request_id: string;
  expected_weight_id: string;
  action: "publish" | "rollback";
  reason: string;
};
export type Weight = {
  weight_id: string;
  age_group: string;
  parent_weight_id: string | null;
  generation: number;
  active: boolean;
  source_job_id: string | null;
};
export type Export = {
  request_id: string;
  scope: "manifest" | "labels" | "feedback" | "weights";
};
export type FileTicket = {
  export_id: string;
  status: "queued" | "ready" | "failed";
  reason: string;
};
export type UserList = {
  items: Array<User>;
};
export type DatasetList = {
  items: Array<Dataset>;
};
export type SampleList = {
  items: Array<Sample>;
};
export type ProjectList = {
  items: Array<Project>;
};
export type AssignmentList = {
  items: Array<Assignment>;
};
export type EventList = {
  items: Array<Event>;
};
export type NoteList = {
  items: Array<Note>;
};
export type SourceList = {
  items: Array<Source>;
};
export type ArchiveItemList = {
  items: Array<ArchiveItem>;
};
export type JobList = {
  items: Array<Job>;
};
export type WeightList = {
  items: Array<Weight>;
};

export interface Operations {
  // 登录
  login: { method: "POST"; path: "/api/collab/v1/auth/login"; params: never; query: never; body: Login; response: Session };
  // 恢复身份
  me: { method: "GET"; path: "/api/collab/v1/me"; params: never; query: never; body: never; response: User };
  // 退出并废止会话
  logout: { method: "POST"; path: "/api/collab/v1/auth/logout"; params: never; query: never; body: never; response: Ok };
  // 选择项目成员
  users: { method: "GET"; path: "/api/collab/v1/users"; params: never; query: never; body: never; response: UserList };
  // 查看数据集、任务、类别和方法
  datasets: { method: "GET"; path: "/api/collab/v1/datasets"; params: never; query: never; body: never; response: DatasetList };
  // 建项目并指定成员
  createProject: { method: "POST"; path: "/api/collab/v1/projects"; params: never; query: never; body: NewProject; response: Project };
  // 项目列表
  projects: { method: "GET"; path: "/api/collab/v1/projects"; params: never; query: never; body: never; response: ProjectList };
  // 按分配状态选病例
  samples: { method: "GET"; path: "/api/collab/v1/projects/{project_id}/cases"; params: {
  project_id: string;
}; query: {
  assigned?: boolean;
}; body: never; response: SampleList };
  // 一例指定一名学生、一名研究生、一名医生
  assign: { method: "POST"; path: "/api/collab/v1/projects/{project_id}/assignments"; params: {
  project_id: string;
}; query: never; body: Assign; response: Assignment };
  // 我的工作单
  inbox: { method: "GET"; path: "/api/collab/v1/assignments"; params: never; query: {
  project_id?: string;
  state?: State;
  mine?: boolean;
}; body: never; response: AssignmentList };
  // 读取版本、疑问和可用操作
  detail: { method: "GET"; path: "/api/collab/v1/assignments/{assignment_id}"; params: {
  assignment_id: string;
}; query: never; body: never; response: Assignment };
  // 生成初稿或新建空白版本
  start: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/runs"; params: {
  assignment_id: string;
}; query: never; body: Start; response: Run };
  // 轮询初稿进度
  run: { method: "GET"; path: "/api/collab/v1/assignments/{assignment_id}/runs/{run_id}"; params: {
  assignment_id: string;
  run_id: string;
}; query: never; body: never; response: Run };
  // 读取当前或历史切片
  frame: { method: "GET"; path: "/api/collab/v1/assignments/{assignment_id}/frame"; params: {
  assignment_id: string;
}; query: {
  plane: Plane;
  slice_index: number;
  label_value: number;
  label_version_id?: number;
  view_revision?: number;
  include_labels?: boolean;
}; body: never; response: Frame };
  // 保存手绘增删
  edit: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/edits"; params: {
  assignment_id: string;
}; query: never; body: ManualEdit; response: Assignment };
  // 新增框选疑问或复核批注
  note: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/notes"; params: {
  assignment_id: string;
}; query: never; body: NewNote; response: Assignment };
  // 交接工作单，首轮仅 submit
  transition: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/transitions"; params: {
  assignment_id: string;
}; query: never; body: Transition; response: Assignment };
  // 查询操作记录及有效用时
  events: { method: "GET"; path: "/api/collab/v1/assignments/{assignment_id}/events"; params: {
  assignment_id: string;
}; query: never; body: never; response: EventList };
  // 两版逐片比较
  diff: { method: "GET"; path: "/api/collab/v1/assignments/{assignment_id}/diff"; params: {
  assignment_id: string;
}; query: {
  plane: Plane;
  slice_index: number;
  label_value: number;
  from_snapshot_id: string;
  to_snapshot_id: string;
}; body: never; response: Diff };
  // 教师审核并发布讲解
  publishNote: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/notes/{note_id}/publish"; params: {
  assignment_id: string;
  note_id: string;
}; query: never; body: Publish; response: Assignment };
  // 读取反馈和已确认错误
  feedback: { method: "GET"; path: "/api/collab/v1/me/feedback"; params: never; query: {
  assignment_id?: string;
  label_value?: number;
  confirmed_error?: boolean;
}; body: never; response: NoteList };
  // 已生效的签字版本清单
  archive: { method: "GET"; path: "/api/collab/v1/projects/{project_id}/archive"; params: {
  project_id: string;
}; query: never; body: never; response: ArchiveItemList };
  // 创建导出任务
  export: { method: "POST"; path: "/api/collab/v1/projects/{project_id}/exports"; params: {
  project_id: string;
}; query: never; body: Export; response: FileTicket };
  // 查看导出状态
  exportState: { method: "GET"; path: "/api/collab/v1/projects/{project_id}/exports/{export_id}"; params: {
  project_id: string;
  export_id: string;
}; query: never; body: never; response: FileTicket };
  // 下载 ZIP
  download: { method: "GET"; path: "/api/collab/v1/projects/{project_id}/exports/{export_id}/file"; params: {
  project_id: string;
  export_id: string;
}; query: never; body: never; response: BINARY };
  // 恢复本人的对话
  conversation: { method: "GET"; path: "/api/collab/v1/assignments/{assignment_id}/agent/messages"; params: {
  assignment_id: string;
}; query: never; body: never; response: Conversation };
  // 主动问答、工具调用或预览
  ask: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/agent/messages"; params: {
  assignment_id: string;
}; query: never; body: Ask; response: Reply };
  // 确认选中区域并写入
  accept: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/previews/accept"; params: {
  assignment_id: string;
}; query: never; body: Accept; response: Assignment };
  // 撤销到本阶段历史修订，追加新修订
  restore: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/restore"; params: {
  assignment_id: string;
}; query: never; body: Restore; response: Assignment };
  // 检索项目规范与获准批注
  evidence: { method: "POST"; path: "/api/collab/v1/assignments/{assignment_id}/evidence"; params: {
  assignment_id: string;
}; query: never; body: EvidenceQuery; response: SourceList };
  // 录入规范并生成引用版本
  protocol: { method: "POST"; path: "/api/collab/v1/projects/{project_id}/protocols"; params: {
  project_id: string;
}; query: never; body: Protocol; response: Source };
  // 更新项目配置
  settings: { method: "PATCH"; path: "/api/collab/v1/projects/{project_id}/settings"; params: {
  project_id: string;
}; query: never; body: Settings; response: Project };
  // 补录婴幼儿项目月龄
  age: { method: "PATCH"; path: "/api/collab/v1/projects/{project_id}/cases/{case_id}/age"; params: {
  project_id: string;
  case_id: string;
}; query: never; body: Age; response: Sample };
  // 创建训练任务
  learn: { method: "POST"; path: "/api/collab/v1/projects/{project_id}/learning/jobs"; params: {
  project_id: string;
}; query: never; body: Learn; response: Job };
  // 查询训练与验证状态
  jobs: { method: "GET"; path: "/api/collab/v1/projects/{project_id}/learning/jobs"; params: {
  project_id: string;
}; query: never; body: never; response: JobList };
  // 查询权重代次及生效状态
  weights: { method: "GET"; path: "/api/collab/v1/projects/{project_id}/weights"; params: {
  project_id: string;
}; query: never; body: never; response: WeightList };
  // 发布或回滚权重
  release: { method: "POST"; path: "/api/collab/v1/projects/{project_id}/learning/jobs/{job_id}/release"; params: {
  project_id: string;
  job_id: string;
}; query: never; body: Release; response: Job };
}

// 后端 API 客户端与类型定义
export type Role = "student" | "teacher";

export function newRequestId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // getRandomValues is also available on an HTTP LAN origin.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

// Kept in memory only. The server checks the current account for every request.
let session: { token:string; admin:boolean; expire:()=>void } | undefined;
export function setWorkspaceSession(value?:typeof session) {
  session=value;
}
export async function workspaceFetch(path:string, options:RequestInit={}) {
  const owner=session;
  const headers=new Headers(options.headers);
  if(owner) {
    const url=new URL(path,window.location.href);
    if(url.origin!==window.location.origin||!url.pathname.startsWith("/api/"))throw Error("无效的平台接口");
    headers.delete("X-Demo-Role");
    headers.set("Authorization","Bearer "+owner.token);
  }
  const response=await fetch(path,{...options,headers,cache:"no-store"});
  if(response.status===401&&owner&&session===owner)owner.expire();
  return response;
}

const ROLE_KEY = "zsyy.role";
export function getRole(): Role {
  if(session)return session.admin?"teacher":"student";
  return (localStorage.getItem(ROLE_KEY) as Role) === "teacher" ? "teacher" : "student";
}
export function setRole(r: Role) {
  if(session)return;
  localStorage.setItem(ROLE_KEY, r);
  window.dispatchEvent(new Event("zsyy-role"));
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(method: string, path: string, body?: unknown, isForm = false, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = {};
  if (getRole() === "teacher") headers["X-Demo-Role"] = "teacher";
  let payload: BodyInit | undefined;
  if (body !== undefined) {
    if (isForm) payload = body as FormData;
    else {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
  }
  let res: Response;
  try {
    res = await workspaceFetch(path, { method, headers, body: payload, signal });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, "无法连接后端服务，请确认后端已启动");
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const d = (data as { detail?: unknown })?.detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg ?? JSON.stringify(x)).join("；") : `请求失败（${res.status}）`;
    throw new ApiError(res.status, msg);
  }
  return data as T;
}

export const api = {
  get: <T,>(p: string, signal?: AbortSignal) => request<T>("GET", p, undefined, false, signal),
  post: <T,>(p: string, b?: unknown) => request<T>("POST", p, b ?? {}),
  put: <T,>(p: string, b?: unknown) => request<T>("PUT", p, b ?? {}),
  patch: <T,>(p: string, b?: unknown) => request<T>("PATCH", p, b ?? {}),
  del: <T,>(p: string) => request<T>("DELETE", p),
  form: <T,>(p: string, f: FormData) => request<T>("POST", p, f, true),
};

export interface OrientationEdge { letter: string; zh: string }
export interface Orientation { top: OrientationEdge; bottom: OrientationEdge; left: OrientationEdge; right: OrientationEdge }

export interface SlicePayload {
  case_id: string;
  plane: string;
  slice_index: number;
  height: number;
  width: number;
  data: number[];
  p_low: number;
  p_high: number;
  vmin: number;
  vmax: number;
  spacing_mm: [number, number];
  orientation: Orientation;
  labels?: string;
}

export interface ExerciseItem {
  id: number;
  title: string;
  case_id: string;
  mode: "practice" | "exam";
  plane: string;
  plane_zh: string;
  target_name: string;
  n_targets: number;
  thumb_slice: number;
  status: string;
  state: "not_started" | "in_progress" | "done";
  attempts: number;
  submitted: number;
  best_dice: number | null;
  latest_dice: number | null;
  last_at: string | null;
  favorite: boolean;
  mistake: boolean;
  dataset_id: string;
  dataset_name: string;
}

export interface DatasetInfo {
  id: string;
  region: string;
  organ: string;
  organ_en: string;
  name: string;
  modality: string;
  task: string;
  n_train?: number;
  n_test?: number;
  license: string;
  url?: string | null;
  accent: string;
  description: string;
  requires?: string;
  source: "catalog" | "registered";
  status: "installed" | "ready" | "catalog";
  status_zh: string;
  install_command: string | null;
  n_cases?: number;
  n_reference?: number;
  n_exercises?: number;
  spec_summary?: { format: string; plane: string; plane_zh: string; training_target: { id: string; name: string; description: string }; label_names: Record<string, string> };
}

export interface DatasetsResponse {
  regions: { id: string; name: string; name_en: string }[];
  datasets: DatasetInfo[];
  default: string;
  adapters: { format: string; description: string }[];
}

export interface ExerciseDetail {
  id: number;
  title: string;
  case_id: string;
  mode: "practice" | "exam";
  plane: string;
  plane_zh: string;
  target_name: string;
  target_description: string;
  instructions: string;
  n_slices: number;
  height: number;
  width: number;
  spacing_mm: [number, number];
  orientation: Orientation;
  target_slices: number[];
  answer_label_version_id: number;
  hints_allowed: boolean;
  favorite: boolean;
  mistake: boolean;
}

export interface MaskOut { slice_index: number; height: number; width: number; mask: string; updated_at?: string }
export interface HintUse { level: number; slice_index: number | null; used_at: string }

export interface AttemptState {
  id: number;
  exercise_id: number;
  attempt_no: number;
  mode: string;
  status: "in_progress" | "submitted";
  answer_label_version_id: number;
  started_at: string;
  updated_at: string;
  submitted_at: string | null;
  masks: MaskOut[];
  hints: HintUse[];
  score: { dice: number; iou: number } | null;
}

export interface RetrievalMethod { id: string; description: string; excluded: string; score_note: string }
export interface RefHit {
  case_id: string;
  plane: string;
  slice_index: number;
  cosine: number;
  rank: number;
  relative_to_top1: number | null;
  image?: SlicePayload;
  labels?: string;
}
export interface HintResponse {
  level: number;
  method?: RetrievalMethod;
  references?: RefHit[];
  query_slice_index?: number;
  teaching_note?: string;
  hints: HintUse[];
}

export interface FeedbackItem { rule: string; level: "good" | "info" | "warn"; text: string }
export interface Summary {
  dice: number;
  iou: number;
  tp: number;
  fp: number;
  fn: number;
  pred_area_mm2: number;
  gt_area_mm2: number;
  area_diff_mm2: number;
  area_diff_pct: number | null;
  missed_fraction: number;
  extra_fraction: number;
  area_unit: string;
  pixel_area_mm2: number;
}
export interface ResultSlice {
  slice_index: number;
  height: number;
  width: number;
  dice: number;
  iou: number;
  tp: number;
  fp: number;
  fn: number;
  pred_area_mm2: number;
  gt_area_mm2: number;
  submitted: boolean;
  student_mask: string;
  gt_mask: string;
  gt_parts: string | null;
  error_map: string;
  parts?: { anterior: { recall: number | null }; posterior: { recall: number | null } };
}
export interface LabelInfo {
  id: number;
  source: string;
  source_zh: string;
  version: number;
  review_status: string;
  review_status_zh: string;
  method: string;
  created_at: string;
  created_by: string;
  notes: string;
  parent_id: number | null;
}
export interface AttemptResult {
  attempt: { id: number; attempt_no: number; mode: string; started_at: string; submitted_at: string };
  exercise: { id: number; title: string; case_id: string; plane: string; plane_zh: string; target_name: string; mode: string; orientation: Orientation; favorite: boolean; mistake: boolean };
  label_version: LabelInfo;
  summary: Summary;
  feedback: FeedbackItem[];
  hints: HintUse[];
  max_hint_level: number;
  slices: ResultSlice[];
  metric_note: string;
  suggest_mistake: boolean;
}

export interface HistoryAttempt {
  id: number;
  exercise_id: number;
  attempt_no: number;
  mode: string;
  started_at: string;
  submitted_at: string;
  title: string;
  case_id: string;
  dice: number;
  iou: number;
  missed_fraction: number;
  extra_fraction: number;
  max_hint_level: number;
  pred_area_mm2: number;
  gt_area_mm2: number;
  hint_uses: number;
  assisted: boolean;
}

export interface Recommendation { exercise: ExerciseItem; priority?: number; reasons: string[]; latest_dice?: number; attempts?: number }
export interface Recommendations { rule: string; items: Recommendation[]; new_suggestions: Recommendation[] }

export interface HomeData {
  summary: {
    published_exercises: number;
    submitted_attempts: number;
    completed_exercises: number;
    mean_latest_dice: number | null;
    independent_attempts: number;
    assisted_attempts: number;
    mistakes: number;
    in_progress: { id: number; exercise_id: number; title: string; updated_at: string }[];
    recent: HistoryAttempt[];
    reference_cases: number;
  };
  recommendations: Recommendations;
}

export interface Meta {
  app: string;
  positioning: string;
  dataset: { name: string; license: string; citation: string; label_names: Record<string, string>; note: string };
  plane: string;
  plane_zh: string;
  training_target: { id: string; name: string; description: string };
  split_note: string;
  role_note: string;
}

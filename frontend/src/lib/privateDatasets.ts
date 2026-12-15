import { api, getRole, setRole } from "./api";
import { base, fetchFrame } from "./imaging";
import { grayCanvas } from "./render";
import { prepareSliceCanvas, sliceDisplay } from "./sliceDisplay";

export const privateBase = base + "/imaging/private-datasets";

export const bodyRegions = {head:"头部", thorax:"胸部", abdomen:"腹部", pelvis:"盆腔", other:"其他部位"} as const;
export type BodyRegion = keyof typeof bodyRegions;

export interface PrivateDataset {
  ours_t1?: boolean;
  region: BodyRegion;
  cover_case_id: string | null;
  task_id: string;
  name: string;
  series: string;
  labels: Record<string, string>;
  sample_count: number;
  completed_count: number;
  in_progress_count: number;
}

export interface PrivateSample {
  age_months?: number;
  weight_group?: string;
  case_id: string;
  name: string;
  has_reference: boolean;
  status: "unstarted" | "in_progress" | "completed";
  label_version_id: number | null;
  revision: number | null;
}

export interface PrivateDatasetDetail extends PrivateDataset {
  cases: PrivateSample[];
}

export const statusName = { unstarted: "待标注", in_progress: "进行中", completed: "已完成" };

export function datasetPath(taskId: string) {
  return privateBase + "/" + encodeURIComponent(taskId);
}

// The local annotation workspace uses the teacher demonstration role.
export function enterAnnotationWorkspace() {
  if (getRole() !== "teacher") setRole("teacher");
}

export async function listResourceDatasets(openWorkspace = false) {
  if (openWorkspace) enterAnnotationWorkspace();
  if (getRole() !== "teacher") return { datasets: [] as PrivateDataset[] };
  return api.get<{ datasets: PrivateDataset[] }>(privateBase);
}

export async function loadDatasetCover(dataset: PrivateDataset, signal?:AbortSignal): Promise<string|null> {
  const label=Number(Object.keys(dataset.labels).find(key=>Number(key)>0));
  if (!dataset.cover_case_id || !label) return null;
  const frame=await fetchFrame({ task_id:dataset.task_id,case_id:dataset.cover_case_id,plane:"axial",
    label_value:label,display_only:true },signal);
  const gray=grayCanvas(frame.gray,{window:255,level:127.5});
  const [dy,dx]=frame.spacing ?? [1,1];
  const aspect=dy>0 && dx>0 ? dy/dx : 1;
  const layout=sliceDisplay(frame.width,frame.height,aspect);
  const cover=document.createElement("canvas");
  const ctx=prepareSliceCanvas(cover,layout,320/Math.max(layout.width,layout.height));
  ctx.drawImage(gray,0,0);
  return cover.toDataURL("image/png");
}

export function loadPrivateDataset(taskId: string) {
  enterAnnotationWorkspace();
  return api.get<PrivateDatasetDetail>(datasetPath(taskId));
}

export function archiveUrl(taskId: string, caseId?: string) {
  return "/reference" + (caseId ? "/" + encodeURIComponent(caseId) : "") + "?" + new URLSearchParams({ dataset: taskId });
}

export function importUrl(taskId?: string) {
  const query = new URLSearchParams({ import: "private" });
  if (taskId) query.set("dataset", taskId);
  return "/annotation?" + query;
}

export function sampleUrl(taskId: string, sample: PrivateSample, version?: number | string) {
  const query = new URLSearchParams({ dataset: taskId, case: sample.case_id });
  if (version != null) {
    query.set("task", taskId);
    query.set("tab", "records");
    query.set("imaging_version", String(version));
  }
  return "/annotation?" + query;
}

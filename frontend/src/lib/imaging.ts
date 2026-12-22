import { api, ApiError, type Orientation } from "./api";
import { b64ToBytes, bytesToB64 } from "./mask";
import { unpackLabelLayers } from "./volumeLabels";

export type Box = [number, number, number, number];
export type Point = [number, number];
export type Intent = "add" | "remove" | "reshape";
export type Version = string | number;
export interface ImagingTask {
  task_id: string; name: string; modality: string; labels: Record<string, string>; plane: string;
  coverage?: unknown; protocol?: string; dataset_id?: string; compatible_datasets?: string[]; reference_scope?: string; private?: boolean;
}
export interface ImagingCase { case_id: string; task_id: string; name: string; dataset_id?: string }
export interface ImagingRun {
  run_id: string; case_id: string; task_id: string; method_id: string; label_version_id: Version;
  metadata?:{age_months?:number; age_group?:string; generation?:number; head_sha256?:string; training_overlap?:string; run_mode?:string; elapsed_seconds?:number; geometry?:{orig_shape?:number[]; shape?:number[]; spacing_mm?:number[]}; weights_source?:string; checkpoint_sha256?:string};
  completed?: boolean; status?: string; error?: string; reason?:string; detail?:string; plane?:string; resume_slice?: number; resume_class?: number; resume_plane?: string;
}
export interface Catalog { tasks: ImagingTask[]; cases: ImagingCase[]; runs: ImagingRun[] }
export interface Method {
  method_id: string; name: string; available: boolean; reason?: string; family: string;
  prompt_requirements?: string[]; coverage?: {scope:string}; target_ids?: number[]; missing_target_ids?: number[];
}
export interface SliceKey { plane: string; slice_index?: number; label_value: number }
export interface FrameQuery extends SliceKey { case_id: string; task_id: string; label_version_id?: Version; include_labels?:boolean; display_only?:boolean; view_revision?:number }
interface SliceContext {
  task_name:string; modality:string; plane:string; slice_number:number; slice_count:number;
  label_value:number; target_name:string|null; name_source:"task_catalog"|"local_training_dictionary"|"unmapped";
}
export interface Frame {
  private_case?: boolean;
  infant_review?: boolean;
  label_layers?: Record<string,string>;
  last_review_box?:Box|null;
  width: number; height: number; total: number; slice_index: number; image: string; mask?: string;
  initial_mask?: string; protected_mask?: string; revision: number; plane: string; completed?: boolean;
  orientation?:Orientation; spacing?:number[]; coverage?: unknown; labels?: Record<string,string>; slice_context?:SliceContext;
}
export interface Region {
  added_pixels?:number; removed_pixels?:number;
  region_id: string; bbox: Box; action: string; reason: string; status: string;
  add_mask: string; remove_mask: string; conflict_mask: string;
  evidence_ids?: string[]; prior_ids?: string[]; source_ids?: string[];
  energy_delta?:unknown; counterevidence?:unknown; vision_review?:{verdict?:string;reason?:string}; energy?: unknown; energy_terms?: unknown; boundary_shift_mm?: number; with_without_prior_changed?: boolean;
  [extra: string]: unknown;
}
export interface Preview {
  recommended_ids?:string[]; age_group?:string|null; protected_pixels?:number;
  evidence?:{region_id:string;neighbor_support_pixels:number;neighbor_measured_pixels:number}[];
  slice_context?:SliceContext & {roi:{covered_pixels:number;draft_label_counts:Record<string,number>;scope:string;edit_goal?:string}};
  preview_id: string; base_revision: number; regions: Region[]; citations?: unknown; views_used?: unknown;
  tool_receipts?: unknown; run_mode: string; reason?: string; [extra: string]: unknown;
}
export interface HistoryItem { revision: number; plane: string; slice_index: number; label_value: number; edit_id?: string; box?:Box; intent?:Intent; edit_goal?:"widen"|"remove_component"; propagatable?:boolean }
export interface Score {
  available: boolean; before?: number | null; after?: number | null; delta?: number | null; cumulative_before?: number | null;
  mask_digest?: string; reason?: string; evaluated_pixels?:number; counts?:{before?:{both_empty?:boolean};after?:{both_empty?:boolean}};
}

export const base = "/api/admin";
const methodNames:Record<string,string>={
  ours_medsam2_bijros:"Ours · MedSAM2-BiJROS 儿童脑分割",
  manual_drawing:"手动勾画",bi_jros_direct:"Bi-JROS 全脑直接分割",bi_jros_native_scores:"Bi-JROS · 原图网格判类",
  brbs_direct:"BRBS 全脑直接分割",nnunet_v2_oasis:"nnU-Net v2 · OASIS 脑 MRI",
  nnunet_v2_heart:"nnU-Net v2 左心房 MRI",nnunet_v2_lung:"nnU-Net v2 原发肺肿瘤 CT",nnunet_v2_hippocampus:"nnU-Net v2 海马亚区 MRI",
  nnunet_v1_heart:"nnU-Net 左心房 MRI",nnunet_v1_lung:"nnU-Net 原发肺肿瘤 CT",nnunet_v1_hippocampus:"nnU-Net 海马亚区 MRI",
  totalsegmentator_ct:"TotalSegmentator 腹部 CT",totalsegmentator_mri:"TotalSegmentator 腹部 MRI",
  monai_spleen_ct:"MONAI 3D U-Net · 脾脏 CT",ct_lung_threshold:"传统肺野分割（HU 阈值与三维连通域）",seeded_region_growing:"带种子的框内区域生长",
};
export const methodTitle=(id:string)=>methodNames[id] || id;
export const planes: Record<string,string> = { axial:"轴位", coronal:"冠状位", sagittal:"矢状位" };
export const intents: Record<Intent,string> = { add:"补漏标", remove:"去多标", reshape:"修边界" };
export function frameUrl(query: FrameQuery) {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query)) if (value != null) params.set(name, String(value));
  return base + "/imaging/frame?" + params;
}
export async function fetchFrame(query: FrameQuery, signal?: AbortSignal) {
  const frame = await api.get<Frame>(frameUrl(query), signal);
  return decodeFrame(query.case_id, frame);
}
export function decodeFrame(caseId: string, frame: Frame) {
  if (!Number.isInteger(frame.width) || !Number.isInteger(frame.height) || frame.width < 1 || frame.height < 1 ||
      !Number.isInteger(frame.slice_index) || frame.slice_index < 0 || frame.slice_index >= frame.total)
    throw new Error("切片几何信息无效，请重新读取影像。");
  const size = frame.width * frame.height;
  const pixels = (encoded: string) => {
    const bytes = b64ToBytes(encoded);
    if (bytes.length !== size) throw new Error("切片数据与原图尺寸不匹配。");
    return bytes;
  };
  return {
    ...frame,
    layers: unpackLabelLayers(frame.label_layers, size),
    gray: { case_id: caseId, width: frame.width, height: frame.height, data: pixels(frame.image) },
    saved: frame.mask ? pixels(frame.mask) : new Uint8Array(size),
    initial: frame.initial_mask ? pixels(frame.initial_mask) : null,
    protected: frame.protected_mask ? pixels(frame.protected_mask) : null,
  };
}
export type LoadedFrame = Awaited<ReturnType<typeof fetchFrame>>;
export function message(err: unknown): string {
  const detail = err instanceof Error ? err.message : String(err);
  if (err instanceof ApiError && err.status === 409) return "版本已有变更。刷新当前修订后可复用此框。 " + detail;
  if (err instanceof ApiError && err.status === 410) return "预览已过期，可用当前框重新计算。 " + detail;
  return detail;
}

export function describe(value: unknown): string {
  if (value == null) return "";
  if (Array.isArray(value)) return value.map(describe).filter(Boolean).join("、");
  if (typeof value === "object") return Object.entries(value).filter(([k])=>!k.endsWith("_mask")).map(([k,v]) => k + " " + describe(v)).join(" · ");
  return String(value);
}

export function integerBox(raw: number[], width: number, height: number): Box {
  return [Math.max(0,Math.floor(raw[0])), Math.max(0,Math.floor(raw[1])),
    Math.min(width,Math.ceil(raw[2])), Math.min(height,Math.ceil(raw[3]))];
}

export function decodeRegion(region: Region, width: number, height: number) {
  const [x0,y0,x1,y1] = region.bbox;
  const count = (x1-x0)*(y1-y0);
  if (!region.bbox.every(Number.isInteger) || x0 < 0 || y0 < 0 || x1 > width || y1 > height || x1 <= x0 || y1 <= y0)
    throw new Error("建议区域坐标超出当前影像，无法显示。");
  const add = b64ToBytes(region.add_mask), remove = b64ToBytes(region.remove_mask), conflict = b64ToBytes(region.conflict_mask);
  if ([add,remove,conflict].some(bytes => bytes.length !== count)) throw new Error("建议区域的掩膜尺寸不一致。");
  return {...region, add, remove, conflict};
}
export type DecodedRegion = ReturnType<typeof decodeRegion>;

// 1 = force foreground, 2 = force background. Each brush operation overrides the previous one at a pixel.
export function compose(frame: LoadedFrame, regions: DecodedRegion[], selected: string[], brush: Uint8Array) {
  const mask = frame.saved.slice(), conflicts = new Uint8Array(mask.length);
  for (const region of regions) {
    const [x0,y0,x1,y1] = region.bbox;
    const accepted = selected.includes(region.region_id);
    let i = 0;
    for (let y=y0; y<y1; y++) for (let x=x0; x<x1; x++,i++) {
      const at = y*frame.width+x;
      if (region.conflict[i]) conflicts[at] = 1;
      if (!accepted || region.conflict[i]) continue;
      if (region.add[i]) mask[at] = 1;
      if (region.remove[i]) mask[at] = 0;
    }
  }
  for (let i=0; i<mask.length; i++) {
    if (brush[i]) mask[i] = brush[i] === 1 ? 1 : 0;
    if (frame.protected?.[i]) {
      if (mask[i] !== frame.saved[i]) conflicts[i] = 1;
      mask[i] = frame.saved[i];
    }
  }
  return {mask, conflicts};
}

export function patch(mask: Uint8Array, width: number, value: number) {
  let x0=width, y0=mask.length/width, x1=0, y1=0;
  for (let i=0; i<mask.length; i++) if (mask[i] === value) {
    const x=i%width, y=Math.floor(i/width);
    x0=Math.min(x0,x); x1=Math.max(x1,x+1); y0=Math.min(y0,y); y1=Math.max(y1,y+1);
  }
  if (x0>=x1 || y0>=y1) return null;
  const bytes = new Uint8Array((x1-x0)*(y1-y0));
  for (let y=y0; y<y1; y++) for (let x=x0; x<x1; x++) bytes[(y-y0)*(x1-x0)+x-x0] = mask[y*width+x] === value ? 1 : 0;
  return {bbox:[x0,y0,x1,y1], mask:bytesToB64(bytes)};
}

export function priorComparison(preview: Preview | null, frame: LoadedFrame) {
  if(!Array.isArray(preview?.tool_receipts))return null;
  const receipt=preview.tool_receipts.find(item=>item?.tool==="graph_cut" && item.status==="succeeded");
  if(!receipt || !Number.isInteger(receipt.with_without_prior_pixels))return null;
  const changed=new Uint8Array(frame.saved.length);
  if(receipt.with_without_prior_pixels===0)return {changed,count:0};
  const patch=receipt.prior_comparison_patch;
  if(!patch || !Array.isArray(patch.bbox) || patch.bbox.length!==4 || !patch.bbox.every(Number.isInteger) || typeof patch.changed_mask!=="string")return null;
  const [x0,y0,x1,y1]=patch.bbox;
  if(x0<0 || y0<0 || x1>frame.width || y1>frame.height || x1<=x0 || y1<=y0)return null;
  let bytes:Uint8Array;
  try{bytes=b64ToBytes(patch.changed_mask);}catch{return null;}
  if(bytes.length!==(x1-x0)*(y1-y0))return null;
  let i=0;
  for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++,i++)if(bytes[i])changed[y*frame.width+x]=4;
  return {changed,count:receipt.with_without_prior_pixels as number};
}

export function draftBoxes(frame:LoadedFrame,query:FrameQuery):Box[] {
  const coverage=frame.coverage;
  if(!coverage || typeof coverage!=="object" || !("regions" in coverage) || !Array.isArray(coverage.regions))return [];
  const sourcePlane="plane" in coverage ? coverage.plane : undefined;
  const bounds:Box[]=[];
  for(const region of coverage.regions){
    if(!region || (region.plane ?? sourcePlane)!==frame.plane || region.slice_index!==frame.slice_index || region.label_value!==query.label_value)continue;
    const box=region.box;
    if(!Array.isArray(box) || box.length!==4 || !box.every(Number.isInteger))continue;
    const [x,y,r,b]=box;
    if(x>=0 && y>=0 && r<=frame.width && b<=frame.height && r>x && b>y)bounds.push([x,y,r,b]);
  }
  return bounds;
}

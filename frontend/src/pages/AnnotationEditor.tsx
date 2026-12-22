import { workspaceFetch } from "../lib/api";
import LegacyVolumeViewer from "../components/LegacyVolumeViewer";
import { currentLabelStyle, labelColor } from "../lib/volumeLabels";
import { useLabelTransparency } from "../lib/useLabelTransparency";
import ReviewComparison from "../components/ReviewComparison";
import CorrectionStudio from "../components/CorrectionStudio";
import type { CorrectionMode } from "../lib/correction";
import { useEffect, useMemo, useRef, useState } from "react";
import { SliceViewer, type SliceViewerHandle, type Tool, type Overlay } from "../components/SliceViewer";
import { api, newRequestId, type SlicePayload } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import AnnotationAssistant from "../components/AnnotationAssistant";
import SliceNavigator from "../components/SliceNavigator";
import { defaultWL } from "../lib/render";

export interface AnnotationCase { id:string; display_name?:string; dataset_id:string; dataset_name:string; target:string; plane:string; initial_slice:number; n_slices:number; shape:number[]; reference_note:string }
export interface AnnotationRun { id:string; case_id:string; method:string; status:string; created_at?:string; error?:string; label_version_id?:number; reviewed_label_id?:number; base_version_id?:number; resume_slice?:number; initial_index?:number; resume_class?:number; saved_count?:number; label_values?:number[]; reference_name?:string }
interface ReviewItem {slice_index:number;label_value:number;reason:string;status:string}
interface ClassSlice {labels:string;height:number;width:number;revision:number;multiverseg?:boolean}
interface LabelSlice extends SlicePayload { mask:string; dataset_gt_mask?:string }

export default function AnnotationEditor({item,run,medsam,onBack,onFinished,onVersion}:{item:AnnotationCase;run:AnnotationRun;medsam:boolean;onBack:()=>void;onFinished:()=>void;onVersion:(version:number,index:number,value:number)=>void}) {
 const usesAtlas=run.method==="bi_jros_atlas";
 useEffect(()=>{window.scrollTo(0,0);},[run.id]);
 const isBiJros=usesAtlas||run.method==="bi_jros";
 const [labelId,setLabelId]=useState(run.reviewed_label_id??run.label_version_id!);
 const [finished,setFinished]=useState(!!run.reviewed_label_id);
 const [index,setIndex]=useState(Math.min(item.n_slices-1,Math.max(0,run.initial_index??run.resume_slice??item.initial_slice)));
 const [slice,setSlice]=useState<LabelSlice|null>(null);
 const [mask,setMask]=useState<Uint8Array|null>(null);
 const [correction,setCorrection]=useState<CorrectionMode|null>(null);
 const [startWithBox,setStartWithBox]=useState(false);
 const [reload,setReload]=useState(0);
 const lastEdit=useRef<{index:number;value:number;before:Uint8Array;revision:number}|null>(null);
 const [version,setVersion]=useState(0);
 const [tool,setTool]=useState<Tool>(isBiJros?"brush":medsam&&run.method==="medsam"?"box":"brush");
 const [selectedClass,setSelectedClass]=useState(run.resume_class??run.label_values?.find(value=>value>0)??11);
 const [classSlice,setClassSlice]=useState<ClassSlice|null>(null);
 const [brush,setBrush]=useState(3);
 const [appendBox,setAppendBox]=useState(false);
 const [box,setBox]=useState<number[]|null>(null);
 const [dirty,setDirty]=useState(false);
 const [islandDiff,setIslandDiff]=useState<Uint8Array|null>(null);
 useEffect(()=>{if(!dirty)setIslandDiff(null);},[dirty]);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState(finished?"这份复核版已保存。点击“继续修改”可从当前轮廓建立新草稿。":run.saved_count?`已打开草稿 #${labelId} 的第 ${index+1} 片，可以继续修改。`:usesAtlas?`已把 ${run.reference_name??"参考 MRI"} 的标签迁移到这例影像。助手将按初稿的形态变化推荐先看的切片。`:isBiJros?"Bi-JROS 整例分割已完成。先选修正类别，再选择修正工具。":run.method==="medsam"&&medsam?"在影像上拖出一个框，松手后我会帮你勾画这一片。":"已生成参考轮廓。需要时用画笔或橡皮修正。");
 const [,setHelp]=useState("");
 const [,setFlow]=useState<"idle"|"box"|"review"|"saved">("idle");
 const imageStage=useRef<HTMLElement>(null);const finishButton=useRef<HTMLButtonElement>(null);
 const [showMulti,setShowMulti]=useState(false);
 const [showAll,setShowAll]=useState(false);
 const [rawLabels,setRawLabels]=useState<string|null>(null);
 const [modelMetrics,setModelMetrics]=useState<{macro_dice:number;per_class_dice:Record<string,number|null>;note:string}|null>(null);
 const supplied=run.label_values ?? [1,11,22,33,44,46,47,48,49,50,51,52,55];
 const modelColors=Object.fromEntries(supplied.filter(v=>v>0).map(v=>[v,labelColor(v)]));
 useEffect(()=>{let alive=true;setRawLabels(null);if(showMulti&&isBiJros)api.get<{labels:string}>(`/api/admin/labels/${labelId}/bi-jros/slices/${index}`).then(r=>{if(alive)setRawLabels(r.labels);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[labelId,index,showMulti,isBiJros]);
 const [showReference,setShowReference]=useState(false);
 const [showMask,setShowMask]=useState(true);
 const [showOtherLabels,setShowOtherLabels]=useState(true);
 const [transparency,setTransparency]=useLabelTransparency();
 const highlight=useMemo(()=>currentLabelStyle(transparency),[transparency]);
 const undo=useRef<Uint8Array|null>(null);const viewer=useRef<SliceViewerHandle>(null);const guard=useRef(false);
 const [savedSlices,setSavedSlices]=useState<number[]>([]);
 const [displayWL,setDisplayWL]=useState<{window:number;level:number}|null>(null);
 const autoWL=useMemo(()=>slice?defaultWL(slice):{window:1,level:0},[slice]);const wl=displayWL??autoWL;
 useEffect(()=>{let alive=true;api.get<{saved_slices:number[]}>(`/api/admin/labels/${labelId}/coverage`).then(r=>{if(alive)setSavedSlices(r.saved_slices);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[labelId,reload]);
 useEffect(()=>{
  let alive=true;setSlice(null);setMask(null);setClassSlice(null);setBox(null);setFlow("idle");undo.current=null;setShowReference(false);
  Promise.all([api.get<LabelSlice>(`/api/admin/labels/${labelId}/slices/${index}`),isBiJros?api.get<ClassSlice>(`/api/admin/labels/${labelId}/classes/slices/${index}`):Promise.resolve(null)]).then(([s,c])=>{if(alive){setSlice(s);setClassSlice(c);setMask(c?b64ToBytes(c.labels).map(v=>v===selectedClass?1:0):b64ToBytes(s.mask));setVersion(v=>v+1);setDirty(false);}}).catch(e=>{if(alive)setError(e.message);});
  return()=>{alive=false;};
 },[labelId,index,reload]);
 useEffect(()=>{
  const warn=(e:BeforeUnloadEvent)=>{if(dirty||busy){e.preventDefault();e.returnValue="";}};
  const nav=(e:MouseEvent)=>{if((dirty||busy)&&(e.target as HTMLElement).closest("a")){e.preventDefault();e.stopPropagation();setError("请先保存草稿或丢弃本片修改，再离开当前标注。");}};
  window.addEventListener("beforeunload",warn);document.addEventListener("click",nav,true);
  return()=>{window.removeEventListener("beforeunload",warn);document.removeEventListener("click",nav,true);};
 },[dirty,busy]);
 const save=async(value=mask)=>{if(!value||!slice)return;if(isBiJros){if(!classSlice)throw new Error("类别数据尚未加载");const result=await api.put<ClassSlice & {protected_pixels:number}>(`/api/admin/labels/${labelId}/classes/slices/${index}`,{height:slice.height,width:slice.width,mask:bytesToB64(value),label_value:selectedClass,revision:classSlice.revision});lastEdit.current={index,value:selectedClass,before:b64ToBytes(classSlice.labels).map(v=>Number(v===selectedClass)),revision:result.revision};setClassSlice({...classSlice,...result});setMask(b64ToBytes(result.labels).map(v=>v===selectedClass?1:0));setVersion(v=>v+1);}else await api.put(`/api/admin/labels/${labelId}/slices/${index}`,{height:slice.height,width:slice.width,mask:bytesToB64(value)});setSavedSlices(old=>old.includes(index)?old:[...old,index]);setDirty(false);if(!isBiJros)setSlice(s=>s?{...s,mask:bytesToB64(value)}:s);};
 const requireSaved=()=>{if(dirty)throw new Error("当前片有未保存的修改。请先点“保存草稿”或“丢弃本片修改”。");};
 const discard=()=>{if(!slice)return;setMask(isBiJros&&classSlice?b64ToBytes(classSlice.labels).map(v=>Number(v===selectedClass)):b64ToBytes(slice.mask));setDirty(false);undo.current=null;setVersion(v=>v+1);setBox(null);setError("");setNotice("已恢复到本片上一次保存的轮廓。");};
 const action=async(fn:()=>Promise<unknown>)=>{if(guard.current)return;guard.current=true;setBusy(true);setError("");try{await fn();}catch(e){setError((e as Error).message);setNotice("操作没有完成，请查看提示后重试。已有草稿仍保留。");setHelp("操作未完成："+(e as Error).message);}finally{guard.current=false;setBusy(false);}};
 const changeSlice=(next:number)=>{if(next<0||next>=item.n_slices||next===index)return;void action(async()=>{requireSaved();setIndex(next);});};
 const segment=(selection:number[])=>void action(async()=>{
  if(!appendBox)requireSaved();setNotice("正在分析你框选的区域，通常需要几秒…");
  const output=await api.post<{mask:string;elapsed_s:number;foreground_pixels:number}>(`/api/admin/labels/${labelId}/slices/${index}/medsam`,{box:selection});
  undo.current=mask?.slice()??null;const predicted=b64ToBytes(output.mask);if(appendBox&&mask)for(let i=0;i<predicted.length;i++)predicted[i]|=mask[i];setMask(predicted);setVersion(v=>v+1);setDirty(true);setAppendBox(false);
  setTool(output.foreground_pixels?"brush":"box");setBox(null);setFlow(output.foreground_pixels?"review":"box");
  setHelp(output.foreground_pixels?"轮廓已生成，尚未保存。请检查轮廓，直接修正后说‘保存草稿’。":"未找到前景，请重新框选，或切换画笔手动勾画。");
  setNotice(output.foreground_pixels?`MedSAM 已完成勾画（模型用时 ${output.elapsed_s} 秒）。可以继续画，满意后保存草稿。`:"模型没有找到前景。试着重新框选，或改用画笔。");
 });
 const finish=()=>void action(async()=>{if(dirty)await save();const result=await api.post<{id:number}>(`/api/admin/labels/${labelId}/approve`,{note:"用户在引导工作台确认；仅对已处理切片负责。"});setFinished(true);setLabelId(result.id);setNotice("复核版已保存。可以下载，也可以从这个版本继续修改。");onFinished();});
 const reopenRequest=useRef("");
 const reopen=()=>void action(async()=>{
  reopenRequest.current ||= newRequestId();
  const next=await api.post<AnnotationRun>(`/api/admin/workflow/versions/${labelId}/reopen`,{request_id:reopenRequest.current});
  onVersion(next.label_version_id!,index,selectedClass);
 });
 const downloadFile=async()=>{requireSaved();const r=await workspaceFetch(`/api/admin/labels/${labelId}/export`,{headers:{"X-Demo-Role":"teacher"}});if(!r.ok){const d=await r.json();throw new Error(d.detail??"下载失败");}const url=URL.createObjectURL(await r.blob());const a=document.createElement("a");a.href=url;a.download=finished?`${item.id}_annotation.zip`:`${item.id}_draft.zip`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
 const download=()=>void action(downloadFile);
 const toggleReference=()=>void action(async()=>{if(showReference){setShowReference(false);return;}const r=await api.get<LabelSlice>(`/api/admin/labels/${labelId}/slices/${index}?include_gt=true`);setSlice(s=>s?{...s,dataset_gt_mask:r.dataset_gt_mask}:s);setShowReference(true);});
 const focusImage=()=>{imageStage.current?.scrollIntoView({behavior:"smooth",block:"center"});};
 const chooseClass=async(value:number)=>{
  if(!isBiJros||!modelColors[value])throw new Error("该类别不可用");
  requireSaved();
  const c=await api.get<ClassSlice>(`/api/admin/labels/${labelId}/classes/slices/${index}`);
  setClassSlice(c);setSelectedClass(value);setMask(b64ToBytes(c.labels).map(v=>v===value?1:0));setVersion(v=>v+1);undo.current=null;setShowMulti(false);setShowAll(false);setTool("brush");setFlow("review");setNotice(`正在修正标签 ${value}，其他类别受到保护。`);
 };
 const [queue,setQueue]=useState<ReviewItem[]|null>(null);
 const reviewPath=`/api/admin/labels/${labelId}/review-queue`;
 useEffect(()=>{
  if(!usesAtlas||finished)return;
  let live=true;
  api.get<{items:ReviewItem[]}>(reviewPath).then(r=>{if(live)setQueue(r.items);}).catch(e=>{if(live)setError((e as Error).message);});
  return ()=>{live=false;};
 },[usesAtlas,finished,reviewPath,reload]);
 const currentReview=queue?.find(r=>r.slice_index===index&&r.label_value===selectedClass);
 const firstPending=queue?.find(r=>r.status==="pending");
 const loadQueue=async()=>{const response=await api.get<{items:ReviewItem[]}>(reviewPath);setQueue(response.items);return response.items;};
 const openItem=async(r:ReviewItem)=>{
  requireSaved();
  if(index===r.slice_index){await chooseClass(r.label_value);}
  else {setSelectedClass(r.label_value);setShowMulti(false);setShowAll(false);setTool("brush");setIndex(r.slice_index);}
  const message=`第 ${r.slice_index+1} 片，标签 ${r.label_value}。${r.reason}。请检查轮廓。`;
  setNotice(message);return message;
 };
 const nextReview=async()=>{const items=await loadQueue();const next=items.find(r=>r.status==="pending");if(next)return openItem(next);const msg=items.length?"优先队列已处理，请查看待再确认项。":"当前规则未发现优先复核线索。";setNotice(msg);return msg;};
 const markReview=async(status:string)=>{
  if(!currentReview)throw new Error("请先定位要复核的项目。");
  requireSaved();
  await api.put(`${reviewPath}/${index}/${selectedClass}?status=${status}`,{});
  const items=await loadQueue();const next=items.find(r=>r.status==="pending");
  const outcome=status==="checked"?"已记为检查通过":"已留待再次确认";
  if(next){const message=await openItem(next);return `${outcome}。${message}`;}
  const message=`${outcome}。本轮待查项目已处理完，可展开列表查看暂缓项。`;setNotice(message);return message;
 };
 const openCorrection=async(mode:CorrectionMode, withBox=false)=>{
  if(showAll)throw new Error("请选择一个要修正的类别。");
  if(!isBiJros||finished||!slice||!classSlice)throw new Error("请先打开可编辑的多类结果。");
  requireSaved();
  setStartWithBox(withBox);setCorrection(mode);
  return "已打开局部纠错，请在图上圈出位置或画出希望的边界。";
 };
 const performCommand=async(command:string,args:Record<string,number>={}):Promise<string>=>{
  if(command==="download"){if(!finished)throw new Error("请先人工确认完成，再下载结果");await downloadFile();return "标注文件已生成，下载已发起。";}
  if(finished)throw new Error("点击“继续修改”，即可基于这份复核版建立可编辑草稿。");
  if(!slice||!mask)throw new Error("影像正在加载，请稍后再试。");
  if(command==="correct_add")return openCorrection("add");
  if(command==="correct_remove")return openCorrection("remove");
  if(command==="correct_boundary")return openCorrection("reshape");
  if(command==="open_review")return nextReview();
  if(command==="check_review"||command==="defer_review")return markReview(command==="check_review"?"checked":"needs_review");
  if(command==="review_reason"){
   const row=currentReview??(await loadQueue()).find(r=>r.status==="pending");
   return row?`初稿第 ${row.slice_index+1} 片，标签 ${row.label_value}。优先查看的依据是：${row.reason}。形态变化也可能是正常解剖，请对照原图。`:"当前没有待查推荐。";
  }
  if(command==="preview_islands"){
   requireSaved();if(!usesAtlas||!classSlice)throw new Error("请打开单样例迁移的可编辑初稿。");
   const found=await api.get<{revision:number;remove_mask:string;regions:number;pixels:number}>(`/api/admin/labels/${labelId}/classes/slices/${index}/island-preview/${selectedClass}`);
   if(found.revision!==classSlice.revision)throw new Error("本片已更新，请重新打开后复核。");
   if(!found.pixels)return "本片未找到满足条件的孤立小块，无需为此修改轮廓。";
   const remove=b64ToBytes(found.remove_mask);undo.current=mask.slice();setIslandDiff(remove);
   setMask(mask.map((v,i)=>remove[i]?0:v));setShowMulti(false);setShowAll(false);setShowMask(true);setDirty(true);setTool("pan");setVersion(v=>v+1);
   const message=`红色标出标签 ${selectedClass} 的 ${found.regions} 个孤立小块，共 ${found.pixels} 像素。每块最多 4 像素，前后两片的邻近位置都没有该标签。检查后可保存或丢弃预览。`;
   setNotice(message);focusImage();return message;
  }
  if(command==="select_class"){await chooseClass(args.label_value);return `已选择标签 ${args.label_value}，直接在影像上修正。`;
  }else if(command==="next_slice"||command==="previous_slice"){
   const next=index+(command==="next_slice"?1:-1);if(next<0||next>=item.n_slices)throw new Error("已到第一片或最后一片");requireSaved();setIndex(next);return `正在打开第 ${next+1} 片。`;
  }else if(command==="select_box"){
   if(isBiJros)return openCorrection(usesAtlas?"reshape":"add",true);
   if(!medsam)throw new Error("MedSAM尚未配置，暂时无法自动分割。可以用画笔手动标注。");
   setAppendBox(false);setShowMulti(false);setShowAll(false);setTool("box");setBox(null);setShowMask(true);setFlow("box");
   const text="已切换到 AI 框选。请在影像上拖框圈住目标，松手后自动分割；不需要再点击执行。";
   setHelp(text);setNotice(text);focusImage();return text;
  }else if(command==="select_brush"||command==="select_eraser"){
   setShowMulti(false);setShowAll(false);setTool(command==="select_brush"?"brush":"eraser");setShowMask(true);setFlow("review");
   const text=command==="select_brush"?"已切换画笔，直接在影像上补画轮廓。修改后说‘保存草稿’。":"已切换橡皮，直接擦除多余轮廓。修改后说‘保存草稿’。";
   setHelp(text);setNotice(text);focusImage();return text;
  }else if(command==="save_draft"){
   if(!dirty){setHelp("当前没有未保存的修改。请先框选或修正轮廓；已有草稿仍保留。");return "当前修改已保存，无需重复保存。";}
   await save();setFlow("saved");setHelp("修改已保存为草稿。确认轮廓无误后，点击‘完成这次标注’生成最终版本。");setNotice("修改已保存。可以继续下一片，也可以完成这次标注。");return "修改已保存为草稿。可以继续下一片，或检查后完成标注。";
  }else if(command==="review_finish"){
   setHelp("请检查轮廓，再点击‘完成这次标注’确认。未保存的修改会一起保存。");setNotice("最后一步：检查轮廓后，点击‘完成这次标注’。");finishButton.current?.scrollIntoView({behavior:"smooth",block:"center"});finishButton.current?.focus({preventScroll:true});return "已定位到完成按钮。请检查轮廓并亲自点击确认，助手不会代替你审核。";
  }else throw new Error("助手返回了不支持的操作，尚未执行。");
 };
 const executeTool=async(name:string,args:Record<string,number>)=>{
  if(guard.current)throw new Error("正在执行另一项操作，请稍候");guard.current=true;setBusy(true);setError("");
  try{return await performCommand(name,args);}catch(e){setError((e as Error).message);throw e;}finally{guard.current=false;setBusy(false);}
 };
 const overlays:Overlay[]=[];
 if(islandDiff&&dirty&&!showMulti)overlays.push({labels:islandDiff,palette:{1:[255,78,68,220]}});
 if(isBiJros&&!showMulti&&!showAll&&classSlice&&showMask&&showOtherLabels)overlays.push({
  labels:b64ToBytes(classSlice.labels).map(v=>v===selectedClass?0:v),
  palette:Object.fromEntries(Object.entries(modelColors).map(([value,color])=>[value,[color[0],color[1],color[2],38] as [number,number,number,number]]))
 });
 if(showAll&&classSlice&&showMask)overlays.push({labels:b64ToBytes(classSlice.labels),palette:modelColors});
 if(showMulti&&rawLabels)overlays.push({labels:b64ToBytes(rawLabels),palette:modelColors});
 if(showReference&&slice?.dataset_gt_mask)overlays.push({labels:b64ToBytes(slice.dataset_gt_mask),palette:{},contour:[{value:1,color:"#f0d38c"}]});
 if(correction&&slice&&classSlice)return <CorrectionStudio transparency={transparency} setTransparency={setTransparency} datasetId={item.dataset_id} labelId={labelId} value={selectedClass} total={item.n_slices} medsam={medsam&&run.method!=="bi_jros"} initialMode={correction} initialBox={startWithBox} method={run.method} initial={{image:slice,classes:classSlice}}
 previous={lastEdit.current?.index===index&&lastEdit.current.value===selectedClass&&lastEdit.current.revision===classSlice.revision?lastEdit.current.before:undefined}
 onClose={i=>{setCorrection(null);setClassSlice(null);setSlice(null);setMask(null);setQueue(null);setIndex(i);setReload(v=>v+1);setShowMulti(false);setShowAll(false);setTool("brush");setNotice("已返回工作台，可以继续检查当前类别。");}}/>;
 return <div className="guided-editor">
  <div className="editor-heading"><button className="btn" disabled={busy} onClick={()=>void action(async()=>{requireSaved();onBack();})}>← 返回影像列表</button><div><h1>{item.dataset_id==="uploaded_brain"?"上传的脑 MRI":item.dataset_id==="oasis_local"?"OASIS 全脑影像":"海马影像"}</h1><p>{item.display_name??item.id} · {finished?"已完成":"标注中"}</p></div><span className="editor-state">{busy?"处理中":dirty?"本片有未保存的修改":finished?"已完成":savedSlices.length?`已存 ${savedSlices.length} 片`:isBiJros?"已生成全脑候选":"尚未保存人工修改"}</span></div>
  <div className="guide-message" role="status"><span className="assistant-avatar">溯</span><div><strong>标注助手</strong><p>{notice}</p>{finished&&<button className="btn btn-primary" disabled={busy} onClick={reopen}>继续修改 · 从复核版 #{labelId} 建草稿</button>}
   {run.base_version_id&&<p>本次修改基于复核版 #{run.base_version_id}。 <button className="btn" disabled={busy||dirty} onClick={()=>onVersion(run.base_version_id!,index,selectedClass)}>返回原版本 #{run.base_version_id}</button></p>}{!finished&&<div className="assistant-next-actions">
   <button className="btn btn-primary" disabled={busy||!dirty} onClick={()=>void action(async()=>{await save();setFlow("saved");setNotice("草稿已保存，可继续画，也可从“我的标注”重新打开。");})}>保存草稿</button>
   {savedSlices.length>0&&<button className="btn" disabled={busy||dirty} onClick={download}>下载已存草稿</button>}
   <button className="btn" disabled={busy||!dirty} onClick={discard}>丢弃本片修改</button>
   {run.method==="medsam"&&<button className="btn" disabled={busy||!mask} onClick={()=>{setAppendBox(true);setTool("box");setBox(null);setNotice("继续框选下一处，新轮廓会追加到本片，点保存草稿后写入。");}}>继续框选追加</button>}</div>}</div></div>
  {error&&<div className="guide-error" role="alert">{error}</div>}
  {isBiJros&&<section className="panel"><strong>优先复核</strong> {usesAtlas&&!finished&&firstPending&&<p>建议先看第 {firstPending.slice_index+1} 片的标签 {firstPending.label_value}。{firstPending.reason}。</p>}<button className="btn" disabled={busy||!slice} onClick={()=>void action(finished?loadQueue:nextReview)}>{finished?"查看复核记录":usesAtlas?"带我去看":queue?"继续复核":"开始复核"}</button>
   {queue&&<><p>推荐 {queue.length} 项 · 已检查 {queue.filter(r=>r.status==="checked").length} · 待再确认 {queue.filter(r=>r.status==="needs_review").length} · 未检查 {queue.filter(r=>r.status==="pending").length}</p>
   {currentReview&&!finished&&<p>第 {index+1} 片 · 标签 {selectedClass} · {currentReview.reason} <button className="btn" disabled={busy||!slice} onClick={()=>void action(()=>markReview("checked"))}>已检查，继续</button> <button className="btn" disabled={busy||!slice} onClick={()=>void action(()=>markReview("needs_review"))}>需要再确认</button></p>}
   <details><summary>查看推荐项与原因</summary>{queue.map(r=><p key={r.slice_index+"-"+r.label_value}>第 {r.slice_index+1} 片 · 标签 {r.label_value} · {r.reason} · {{pending:"未检查",checked:"已检查",needs_review:"待再确认"}[r.status]} {!finished&&<button disabled={busy||!slice} onClick={()=>void action(()=>openItem(r))}>定位</button>}</p>)}</details></>}</section>}
  {isBiJros&&queue&&<ReviewComparison labelId={labelId} index={index} value={selectedClass} total={item.n_slices} onSelect={changeSlice} disabled={busy||dirty||!slice}/>}
  <div className="guided-edit-grid"><section ref={imageStage} className="image-stage"><div className="image-stage-top"><span>{item.plane==="coronal"?"冠状面":"矢状面"} · 第 {index+1} / {item.n_slices} 片</span><button onClick={()=>viewer.current?.fit()}>适应窗口</button></div>
   <LegacyVolumeViewer endpoint={`/api/admin/labels/${labelId}/frames?mode=${isBiJros?(showMulti?"raw":"classes"):"binary"}&include_gt=${showReference}`}
    plane={item.plane} index={index} onSliceChange={changeSlice} navigationDisabled={busy||dirty||!slice} revision={reload+ (classSlice?.revision??0)}
    layer={showMask?(isBiJros?"classes":"binary"):"image"} label={!showMulti&&!showAll?(isBiJros?selectedClass:1):undefined}
    labelTransparency={transparency} palette={isBiJros?modelColors:undefined}>
   <SliceViewer ref={viewer} pixelAspect={slice?slice.spacing_mm[0]/slice.spacing_mm[1]:1} image={slice} wl={wl} mask={mask} maskVersion={version} showMask={showMask&&!showMulti&&!showAll} editable={!busy&&!finished&&!showMulti&&!showAll} tool={tool} brushSize={brush} box={box} onBoxChange={setBox} onBoxComplete={segment}
   onStrokeStart={()=>{setIslandDiff(null);undo.current=mask?.slice()??null;}} onStrokeCancel={()=>{if(undo.current){setMask(undo.current.slice());setVersion(v=>v+1);}}}
    onStrokeEnd={changed=>{if(changed){if(isBiJros&&classSlice&&mask){const labels=b64ToBytes(classSlice.labels);for(let i=0;i<mask.length;i++)if(labels[i]!==0&&labels[i]!==selectedClass)mask[i]=0;}setFlow("review");setDirty(true);setVersion(v=>v+1);}}} orientation={slice?.orientation} overlays={overlays} className="guided-viewer" maskFill={highlight.fill} maskLine={highlight.line} label={showAll?"全部已保存标签 · 只读":showMulti?"Bi-JROS 原始多类预测 · 只读查看":finished?"已确认轮廓":tool==="box"?"拖出矩形框，松手开始AI勾画":"直接在影像上修正轮廓"}/>
   </LegacyVolumeViewer>
   <div className="slice-navigation"><button disabled={busy||!slice||index===0} onClick={()=>changeSlice(index-1)}>上一片</button><input aria-label="切片位置" type="range" min={0} max={item.n_slices-1} value={index} disabled={busy||!slice} onChange={e=>changeSlice(Number(e.target.value))}/><button disabled={busy||!slice||index===item.n_slices-1} onClick={()=>changeSlice(index+1)}>下一片</button></div><SliceNavigator caseId={item.id} total={item.n_slices} index={index} onSelect={changeSlice} disabled={busy||!slice} saved={savedSlices}/></section>
   <aside className="editor-tools"><h2>{finished?"结果已保存":"调整轮廓"}</h2>{isBiJros&&<label className="field">修正类别<select aria-label="修正类别" disabled={busy||dirty||!classSlice} value={showAll?"all":selectedClass} onChange={e=>{const value=e.target.value;void action(async()=>{if(value==="all"){requireSaved();setShowMulti(false);setShowAll(true);setShowMask(true);setTool("pan");}else await chooseClass(Number(value));});}}><option value="all">全部标签（叠加查看）</option>{Object.keys(modelColors).map(v=><option key={v} value={v}>标签 {v}{run.method==="bi_jros" && item.dataset_id==="oasis_local" && v==="22"?" · 大脑皮层":""}</option>)}</select><span className="small">只修改选中类别，不覆盖其他类别。调整类别交界时，先擦除原类别，再切换类别补画。</span></label>}
    {!showMulti&&!showAll&&showMask&&<section className="label-highlight" aria-label="当前标签显示">
     <strong><i/>当前标签 {isBiJros?selectedClass:""}</strong>
     <p>{mask&&!mask.some(Boolean)?"当前切片没有此标签的轮廓。":"亮蓝色区域和边线表示当前标签。"}</p>
     <label className="imaging-transparency">标注透明度<input aria-label="标注透明度" type="range" min={0} max={100} step={1} value={transparency} onChange={e=>setTransparency(e.target.valueAsNumber)}/><span>{transparency}%</span></label>
     {isBiJros&&<label className="check"><input type="checkbox" checked={showOtherLabels} onChange={e=>setShowOtherLabels(e.target.checked)}/>显示其他标签（淡色）</label>}
    </section>}
    {!finished&&!showAll&&<><p className="muted small">{isBiJros?"选择类别后，可以补漏标、去多标或重画边界。":run.method==="medsam"?"当前是单目标框选，每片保存一个轮廓。要按类别修改 OASIS，请返回影像列表，选择 Bi-JROS 新建标注。":"用画笔补画，用橡皮去掉多余部分。"}</p>{isBiJros&&<>
     {(usesAtlas?(classSlice?.multiverseg||medsam):item.dataset_id==="oasis_local"&&selectedClass===22)&&<button className="btn btn-primary" disabled={busy||!classSlice} onClick={()=>void action(()=>openCorrection(usesAtlas?"reshape":"add",true))}>{usesAtlas?"AI 框选修正":"框选并复核皮层"}</button>}
     <div className="drawing-tools">{([["add","少画了一块"],["remove","多画了一块"],["reshape","边界不对"]] as const).map(([mode,title])=><button key={mode} disabled={busy||!classSlice} onClick={()=>void action(()=>openCorrection(mode))}>{title}</button>)}</div></>}<div className="drawing-tools">{([...(medsam&&!isBiJros?[["box","AI 框选"]]:[]),["brush","画笔"],["eraser","橡皮"],["pan","平移"]] as [Tool,string][]).map(([id,name])=><button key={id} disabled={busy||showAll} className={tool===id?"selected":""} onClick={()=>{setTool(id);if(id!=="pan")setShowMulti(false);setShowAll(false);}}>{name}</button>)}</div>
    {(tool==="brush"||tool==="eraser")&&<label className="field">笔刷大小 · {brush}<input type="range" min={1} max={12} value={brush} onChange={e=>setBrush(Number(e.target.value))}/></label>}<button className="btn" disabled={busy||!undo.current} onClick={()=>{if(undo.current){setIslandDiff(null);const old=mask?.slice()??null;setMask(undo.current.slice());undo.current=old;setVersion(v=>v+1);setDirty(true);}}}>撤销上一步</button></>}
    <AnnotationAssistant context={{stage:"edit",method:run.method,label_values:run.label_values,finished,selected_class:selectedClass,slice_index:index,dirty,atlas_box:usesAtlas&&Boolean(classSlice?.multiverseg||medsam),review_pending:currentReview?.status==="pending"}} execute={executeTool} disabled={busy||!slice||showAll}/>
    {isBiJros&&<section className="reference-details"><label className="check"><input type="checkbox" checked={showMulti} onChange={e=>{setShowAll(false);setShowMulti(e.target.checked);if(e.target.checked)setTool("pan");}}/>{usesAtlas?"查看原始参考迁移结果":"查看 Bi-JROS 原始多类预测"}</label><p>原始预测只读。关闭后查看并修正当前类别，下载包含修正后的多类别文件。{run.method==="bi_jros" && item.dataset_id==="oasis_local"?"本地标签 22 对应大脑皮层。":"类别名称以当前数据集定义为准。"}</p>{(showAll||showMulti)&&<div className="model-legend">{Object.entries(modelColors).map(([id,c])=><span key={id}><i style={{background:`rgb(${c[0]},${c[1]},${c[2]})`}}/>标签 {id}</span>)}</div>}{!usesAtlas&&<button className="btn" disabled={busy} onClick={()=>void action(async()=>{setModelMetrics(await api.get(`/api/admin/labels/${labelId}/bi-jros/evaluation`));})}>评估原始多类预测</button>}{modelMetrics&&<div data-testid="bijros-metrics"><p>13类平均 Dice：{modelMetrics.macro_dice.toFixed(4)}</p><p>{modelMetrics.note}</p><details><summary>各标签 Dice</summary>{Object.entries(modelMetrics.per_class_dice).map(([id,d])=><p key={id}>标签 {id}：{d?.toFixed(4)??"双方缺失"}</p>)}</details></div>}</section>}
    <details className="reference-details"><summary>影像显示 · 窗宽窗位与缩放</summary><label className="field">窗宽 {wl.window.toFixed(0)}<input aria-label="窗宽" type="range" min={1} max={Math.max(2,(slice?.vmax??1000)-(slice?.vmin??0))} value={wl.window} onChange={e=>setDisplayWL({...wl,window:Number(e.target.value)})}/></label><label className="field">窗位 {wl.level.toFixed(0)}<input aria-label="窗位" type="range" min={slice?.vmin??0} max={slice?.vmax??1000} value={wl.level} onChange={e=>setDisplayWL({...wl,level:Number(e.target.value)})}/></label><button className="btn" onClick={()=>setDisplayWL(null)}>重置窗宽窗位</button><button className="btn" onClick={()=>viewer.current?.zoomBy(1.25)}>放大</button><button className="btn" onClick={()=>viewer.current?.zoomBy(.8)}>缩小</button></details>
    <label className="check"><input type="checkbox" checked={showMask} onChange={e=>setShowMask(e.target.checked)}/>显示我的轮廓</label>

    {!usesAtlas&&<details className="reference-details"><summary>需要对照时再打开</summary><button className="btn" disabled={busy} onClick={toggleReference}>{showReference?"隐藏数据集参考":"查看数据集参考"}</button><p className="small muted">{item.reference_note}</p></details>}
    <div className="editor-footer-actions">{finished?<button className="btn btn-primary" disabled={busy} onClick={download}>下载标注文件</button>:<><button ref={finishButton} className="btn btn-primary" disabled={busy||!slice||showAll} onClick={finish}>完成这次标注</button></>}<p className="small muted">{run.method==="medsam"?"只保存已处理切片。未处理区域不代表正常或无病变。":isBiJros?"逐类修正会单独保存；原始预测仍保留。未修改切片仍是模型候选，需要人工检查。":"请检查轮廓再完成。参考迁移结果可能不准确。"}</p></div>
    <details className="reference-details"><summary>本次使用了什么</summary><p className="small">{usesAtlas?`Bi-JROS 配准解码器 · 单参考 ${run.reference_name} · 最近邻迁移原始标签编号。`:isBiJros?"此历史初稿来自 Bi-JROS 分割解码器，可逐类查看与编辑。":run.method==="medsam"?"MedSAM ViT-B · 本机GPU推理 · 用户框提示":"灰度/HOG相似检索与标签迁移"}</p><p className="small muted">Bi-JROS为实验性接入，权重训练数据范围待核实。本工作台不提供诊断。</p></details>
   </aside></div>
 </div>;
}

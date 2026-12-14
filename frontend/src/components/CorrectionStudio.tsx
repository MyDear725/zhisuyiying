import LegacyVolumeViewer from "./LegacyVolumeViewer";
import { useEffect, useRef, useState } from "react";
import { SliceViewer, type Tool } from "./SliceViewer";
import AnnotationAssistant from "./AnnotationAssistant";
import SliceDicePreview from "./SliceDicePreview";
import CortexEvidencePanel, {type CortexEvidence, type Decision} from "./CortexEvidencePanel";
import { api, ApiError, type SlicePayload } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import { defaultWL } from "../lib/render";
import { currentLabelStyle } from "../lib/volumeLabels";
import { applyBox, difference, transferEdit, type CorrectionMode } from "../lib/correction";

export interface ClassFrame {labels:string; height:number; width:number; revision:number; point_review?:boolean; multiverseg?:boolean}
interface Frame { image:SlicePayload; classes:ClassFrame }
interface Example {image:SlicePayload; revision:number; lastDelta?:Uint8Array}
interface ReviewPreview {result:CortexEvidence; choices:Decision[]; focus:number; summary:string}
interface StoredBox {id:number;box:number[];created_at:string;legacy:boolean}
interface KnowledgeRegion {
 operation:"add"|"remove";pixels:number[];size:number;box:number[];neighbor_count:number;neighbor_supported:number;
 available:boolean;reason:string;flagged_pixels:number[];flagged:number;
 intensity_supported?:number;median_intensity?:number;gray_min?:number;gray_max?:number;
}
interface KnowledgeCheck {available:boolean;reason:string;flag_mask:string;flagged_added:number;flagged_removed:number;unavailable_regions:number;regions:KnowledgeRegion[];revision:number;source:string}
const modes = {add:"补漏标",remove:"去多标",reshape:"重画边界"} as const;

export default function CorrectionStudio({labelId,value,total,initial,initialMode,initialBox,method,datasetId,previous,medsam,onClose,transparency,setTransparency}:{
 transparency:number;setTransparency:(value:number)=>void;
 labelId:number;value:number;total:number;initial:Frame;initialMode:CorrectionMode;initialBox:boolean;method:string;datasetId:string;
 previous?:Uint8Array;medsam:boolean;onClose:(index:number)=>void;
}) {
 const highlight=currentLabelStyle(transparency);
 const binary=(classes:ClassFrame)=>b64ToBytes(classes.labels).map(v=>Number(v===value));
 const [frame,setFrame]=useState(initial);
 const [requestedIndex,setRequestedIndex]=useState<number|null>(null);
 const [work,setWork]=useState(()=>binary(initial.classes));
 const [example,setExample]=useState<Example|null>(()=>initial.classes.revision>0?{
  image:initial.image,revision:initial.classes.revision,
  lastDelta:previous?difference(previous,binary(initial.classes)).colors:undefined
 }:null);
 const [scope,setScope]=useState<"all"|"last">("all");
 const [mode,setMode]=useState(initialMode);
 const nativeCortex=datasetId==="oasis_local" && method==="bi_jros" && value===22;
 const cortex=nativeCortex && mode==="add";
 const primary=method==="bi_jros_atlas"&&initial.classes.multiverseg===true;
 const boxEnabled=primary||cortex||medsam;
 const preferBox=useRef(initialBox);
 const alternate=method==="bi_jros_atlas"&&initial.classes.point_review===true;
 const canPoint=(m:CorrectionMode)=>m!=="reshape"&&(primary||(m==="remove"&&alternate));
 const [pointEngine,setPointEngine]=useState<"multiverseg"|"nninteractive">(primary?"multiverseg":"nninteractive");
 const pointAvailable=canPoint(mode);
 const pointHint=(m:CorrectionMode)=>m==="add"?"点一下漏标区域中的背景像素，查看补标预览。":"点一下本类多画的像素，查看擦除预览。";
 const defaultTool=(m:CorrectionMode):Tool=>{
  const hasBox=primary||(nativeCortex&&m==="add")||medsam;
  if(hasBox&&preferBox.current)return "box";
  if(canPoint(m))return "point";
  return hasBox?"box":m==="remove"?"eraser":"brush";
 };
 const [tool,setTool]=useState<Tool>(defaultTool(initialMode));
 const [version,setVersion]=useState(0), [brush,setBrush]=useState(3);
 const [box,setBox]=useState<number[]|null>(null);
 const [boxFailed,setBoxFailed]=useState(false);
 const [busy,setBusy]=useState(false), lock=useRef(false);
 const [note,setNote]=useState(tool==="point"?pointHint(initialMode):boxEnabled?"在影像上框一次，松开后查看建议。":"用画笔或橡皮在当前标签上示范修改。");
 useEffect(()=>{window.scrollTo(0,0);},[]);
 const [showBefore,setShowBefore]=useState(false);
 const [review,setReview]=useState<ReviewPreview|null>(null);
 const [knowledge,setKnowledge]=useState<KnowledgeCheck|null>(null);
 const [knowledgeFocus,setKnowledgeFocus]=useState(0);
 const [showWeak,setShowWeak]=useState(false);
 const resetReview=()=>{setReview(null);setShowWeak(false);};
 const pending=review?.choices.some(v=>v===null)??false;
 const [basis,setBasis]=useState("依据当前片的局部示范。");
 const [confirmExit,setConfirmExit]=useState(false);
 const [history,setHistory]=useState<string[]>([]);
 const undo=useRef<Uint8Array|null>(null);
 const labels=b64ToBytes(frame.classes.labels);
 const base=binary(frame.classes);
 const delta=difference(base,work);
 const dirty=!!(delta.added||delta.removed);
 const index=frame.image.slice_index;
 const path=`/api/admin/labels/${labelId}`;
 const [stored,setStored]=useState<StoredBox[]>([]);
 const [boxId,setBoxId]=useState(0);
 const [historyError,setHistoryError]=useState("");
 useEffect(()=>{
  let active=true;setStored([]);setBoxId(0);setHistoryError("");
  if(cortex)api.get<{boxes:StoredBox[]}>(`${path}/slices/${index}/cortex-review/boxes`).then(({boxes})=>{
   if(active){setStored(boxes);setBoxId(boxes[0]?.id??0);}
  }).catch(e=>{if(active)setHistoryError((e as Error).message);});
  return ()=>{active=false;};
 },[cortex,path,index,review?.result]);
 const replace=(next:Uint8Array)=>{resetReview();setKnowledge(null);undo.current=work.slice();setWork(next);setVersion(v=>v+1);setConfirmExit(false);};
 useEffect(()=>{
  const warn=(e:BeforeUnloadEvent)=>{if(dirty||busy||pending){e.preventDefault();e.returnValue="";}};
  const nav=(e:MouseEvent)=>{if((dirty||busy||pending)&&(e.target as HTMLElement).closest("a:not([target='_blank'])")){e.preventDefault();e.stopPropagation();setNote("请先接受修改或丢弃预览。");}};
  window.addEventListener("beforeunload",warn);document.addEventListener("click",nav,true);
  return ()=>{window.removeEventListener("beforeunload",warn);document.removeEventListener("click",nav,true);};
 },[dirty,busy,pending]);
 async function run(fn:()=>Promise<string>){if(lock.current)throw new Error("工具正在执行");lock.current=true;setBusy(true);
  try{const msg=await fn();setNote(msg);return msg;}catch(e){setNote((e as Error).message);throw e;}
  finally{lock.current=false;setBusy(false);}
 }
 const click=(fn:()=>Promise<string>)=>void run(fn).catch(()=>{});
 async function proposePoint(x:number,y:number){
  if(dirty||pending)throw new Error("请先保存或丢弃本片预览。");
  const result=await api.post<{model:string;revision:number;mask:string;changed_pixels:number}>(`${path}/classes/slices/${index}/point-preview`,{x,y,value,revision:frame.classes.revision,operation:mode,engine:pointEngine});
  if(result.revision!==frame.classes.revision)throw new Error("本片已更新，请重新打开。");
  if(!result.changed_pixels)return "模型在点选位置没有给出符合条件的改动。可以换一点或用画笔。";
  const reason=`${result.model} 根据${pointEngine==="multiverseg"?"参考影像及标签、本片初稿":"三维初稿及目标影像"}和你的点选，建议${mode==="add"?"补入":"去除"} ${result.changed_pixels} 像素。`;
  replace(b64ToBytes(result.mask));setBasis(reason);setShowBefore(false);
  return reason+"请对照修改前，再决定是否保存。";
 }
 async function proposeBox(selection:number[]){
  if(pending)throw new Error("请先处理本次分歧，或丢弃预览。");
  if(primary){
   if(dirty)throw new Error("请先保存或丢弃当前预览，再框选下一处。");
   const result=await api.post<{model:string;mask:string;revision:number;added:number;removed:number}>(`${path}/classes/slices/${index}/box-preview`,{box:selection,operation:mode,value,revision:frame.classes.revision});
   if(result.revision!==frame.classes.revision)throw new Error("切片版本已更新，请重新打开。");
   setBox(selection);setShowBefore(false);
   const reason="MultiverSeg 对照参考影像及其标签、本片影像和初稿，仅在有框与无框两次预测一致时建议修改。";
   setBasis(reason);
   if(!result.added&&!result.removed)return "框内没有满足当前修改条件的像素。可调整框或直接用画笔修改。";
   replace(b64ToBytes(result.mask));
   return `框内建议补入 ${result.added}、移除 ${result.removed} 像素。${reason}`;
  }
  if(cortex){
   if(dirty)throw new Error("请先保存或丢弃本片已有修改，再框选下一处。");
   const result=await api.post<CortexEvidence>(`${path}/slices/${index}/cortex-review/box`,{
    label_value:value,revision:frame.classes.revision,height:frame.image.height,width:frame.image.width,box:selection});
   const agreed=b64ToBytes(result.agreement_mask);
   const summary=result.reference.available
    ? `三项依据共同支持 ${result.agreed} 个新增像素，${result.regions.length} 处分歧可逐区查看。`
    : `${result.reference.reason}。本次采用本片和邻片建议。`;
   setShowBefore(false);setBox(selection);setBasis(summary);
   replace(work.map((v,i)=>v||agreed[i]));
   setReview({result,choices:result.regions.map(()=>null),focus:0,summary});
   return summary;
  }
  if(!medsam)throw new Error("该标签或操作可用画笔、橡皮修正。");
  const out=await api.post<{mask:string;foreground_pixels:number}>(`${path}/slices/${index}/medsam`,{box:selection,label_value:value,operation:mode});
  setBox(null);
  if(!out.foreground_pixels)return "框内没有找到候选，请调整框或使用画笔。";
  setShowBefore(false);setBasis("依据框选区域内的 MedSAM 候选与人工微调。");
  const next=applyBox(work,labels,value,b64ToBytes(out.mask),frame.image.width,selection,mode);
  replace(next);const d=difference(work,next);return `本次框选建议增加 ${d.added}、移除 ${d.removed} 像素。请查看彩色差异，可继续微调。`;
 }
 async function reviewBox(selection:number[]){
  setBoxFailed(false);setBox(selection);
  try{return await proposeBox(selection);}
  catch(error){
   setBoxFailed(true);
   if(error instanceof ApiError&&error.status===405)throw new Error("当前服务尚未加载画框接口。框已保留，服务更新后可点“重试这个框”。");
   throw error;
  }
 }
 async function executeKnowledge(){
  if(!nativeCortex)throw new Error("当前规则只适用于本地 OASIS 标签 22。");
  if(!dirty)throw new Error("请先在当前片形成未保存的增删预览，再检查修改依据。");
  const result=await api.post<KnowledgeCheck>(`${path}/classes/slices/${index}/knowledge-preview`,
   {height:frame.image.height,width:frame.image.width,revision:frame.classes.revision,label_value:value,mask:bytesToB64(work)});
  if(result.revision!==frame.classes.revision)throw new Error("切片已更新，请重新打开。");
  setKnowledge(result);setKnowledgeFocus(0);setShowBefore(false);
  return result.available?`检查了 ${result.regions.length} 处：${result.flagged_added} 个新增像素、${result.flagged_removed} 个移除像素需要复查。紫色显示位置，请逐处查看。`:`未能判定：${result.reason} 请直接检查轮廓。`;
 }
 function explainKnowledgeRegion(region:KnowledgeRegion){
  const action=region.operation==="add"?"新增":"移除";
  const neighbor=`${region.neighbor_count} 张邻片中，${region.neighbor_supported}/${region.size} 个像素附近有标签 22`;
  if(!region.available)return `本区${action} ${region.size} 像素；${neighbor}。灰度依据不足：${region.reason} 暂无法给出标记建议，请人工查看。`;
  const gray=`本区灰度中位数 ${region.median_intensity!.toFixed(1)}，局部参考范围 ${region.gray_min!.toFixed(1)}～${region.gray_max!.toFixed(1)}；${region.intensity_supported}/${region.size} 个像素在此范围内`;
  const conclusion=region.operation==="add"?"新增时，缺少灰度或邻片支持的像素会被标记":"移除时，同时得到灰度和邻片支持的像素会被标记";
  return `本区${action} ${region.size} 像素。\n${gray}。\n${neighbor}。\n${conclusion}，本区共 ${region.flagged} 像素。结果仅供复查。`;
 }
 async function reuseBox(){
  if(!cortex)throw new Error("请先选择 OASIS 标签 22 的补漏标模式。");
  if(review)return review.summary;
  if(dirty)throw new Error("请先保存或丢弃当前手工修改，再复用上次的框。");
  const saved=stored.find(item=>item.id===boxId);
  if(!saved)throw new Error("本片没有选中的历史框，请先选择或框选。");
  return reviewBox(saved.box);
 }
 async function accept(keepUnresolved=false){
  if(pending&&!keepUnresolved)throw new Error("请先处理分歧或选择其余区域保持原状。");
  if(!dirty)return "当前没有待接受的差异。";
  const r=await api.put<ClassFrame>(`${path}/classes/slices/${index}`,{height:frame.image.height,width:frame.image.width,revision:frame.classes.revision,label_value:value,mask:bytesToB64(work)});
  const saved=binary(r);const d=difference(base,saved);setExample({image:frame.image,revision:r.revision,lastDelta:d.colors});
  resetReview();setKnowledge(null);setBox(null);setFrame({...frame,classes:r});setWork(saved);undo.current=null;setConfirmExit(false);
  const msg=`已接受第 ${index+1} 片标签 ${value} 的修改，增加 ${d.added}、移除 ${d.removed} 像素。`;
  setHistory(old=>[...old,msg]);return msg;
 }
 async function browse(next:number) {
  if(next<0||next>=total||next===index)return "";
  if(dirty||pending)throw new Error("请先保存或丢弃当前预览，再切换切片。");
  setRequestedIndex(next);
  try {
   const [image,classes]=await Promise.all([api.get<SlicePayload>(`${path}/slices/${next}`),api.get<ClassFrame>(`${path}/classes/slices/${next}`)]);
   resetReview(); setKnowledge(null); setBox(null); setShowBefore(false); setFrame({image,classes});
   setWork(binary(classes)); undo.current=null; setVersion(v=>v+1);
   return `已打开第 ${next+1} 片`;
  } finally { setRequestedIndex(null); }
 }
 async function neighbor(step:number){
  if(dirty||pending)throw new Error("先接受当前修改，再以它为示范。也可以丢弃本片建议。");
  if(!example)throw new Error("先示范并接受一次修改。");
  const next=example.image.slice_index+step;
  if(next<0||next>=total)throw new Error("该方向已经到达影像边缘。");
  const sourceIndex=example.image.slice_index, cumulative=scope==="all"||!example.lastDelta;
  const [image,classes,source,raw]=await Promise.all([
   api.get<SlicePayload>(`${path}/slices/${next}`),api.get<ClassFrame>(`${path}/classes/slices/${next}`),
   api.get<ClassFrame>(`${path}/classes/slices/${sourceIndex}`),
   cumulative?api.get<{labels:string}>(`${path}/bi-jros/slices/${sourceIndex}`):null
  ]);
  if(source.revision!==example.revision)throw new Error("示范片已被更新，请重新打开该片再预览。");
  const signed=raw?difference(b64ToBytes(raw.labels).map(v=>Number(v===value)),binary(source)).colors:example.lastDelta!;
  if(!signed.some(Boolean))throw new Error(`第 ${sourceIndex+1} 片标签 ${value} 在所选范围内没有可延续的改动。`);
  const proposal=transferEdit(example.image,image,signed,b64ToBytes(classes.labels),value);
  setBasis(`参照第 ${example.image.slice_index+1} 片，局部灰度匹配位移（${proposal.dx}, ${proposal.dy}）像素，跳过 ${proposal.blocked} 个冲突像素。`);setShowBefore(false);
  resetReview();setKnowledge(null);setFrame({image,classes});setWork(proposal.result);setBox(null);undo.current=null;setTool("brush");setVersion(v=>v+1);
  const d=difference(binary(classes),proposal.result);
  return `参照第 ${example.image.slice_index+1} 片，在第 ${next+1} 片局部匹配位移（${proposal.dx}, ${proposal.dy}）像素。建议增加 ${d.added}、移除 ${d.removed} 像素；与其他标签冲突的 ${proposal.blocked} 像素已跳过。`;
 }
 const selectMode=(m:CorrectionMode)=>{if(m!==mode){resetReview();setKnowledge(null);}setShowBefore(false);setMode(m);setPointEngine(primary?"multiverseg":"nninteractive");setTool(defaultTool(m));setBox(null);return defaultTool(m)==="point"?pointHint(m):`已选择${modes[m]}，请在图上指出位置。`;};
 function decide(choices:Decision[]){
  if(!review)return;
  const next=work.slice();
  review.result.regions.forEach((g,i)=>{
   if(choices[i]!==review.choices[i])for(const j of g.pixels)next[j]=choices[i]?1:0;
  });
  const nextFocus=choices.indexOf(null);
  setReview({...review,choices,focus:nextFocus<0?review.focus:nextFocus});
  setWork(next);setVersion(v=>v+1);setShowBefore(false);
 }
 const overlay=new Uint8Array(work.length);
 let focusedBounds:number[]|null=null;
 if(review){
  if(showWeak&&review.result.weak_mask)overlay.set(b64ToBytes(review.result.weak_mask).map(v=>v?3:0));
  review.result.regions.forEach((g,i)=>{
   const color=i===review.focus?2:review.choices[i]===null?1:0;
   if(color)for(const j of g.pixels)overlay[j]=color;
   if(i===review.focus&&pending){
    const w=frame.image.width,h=frame.image.height;
    let x0=w,y0=h,x1=0,y1=0;
    for(const j of g.pixels){const x=j%w,y=Math.floor(j/w);x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);}
    focusedBounds=[Math.max(0,x0-3),Math.max(0,y0-3),Math.min(w,x1+4),Math.min(h,y1+4)];
   }
  });
 }
 const knowledgeRegion=knowledge?.regions[knowledgeFocus];
 const knowledgeOverlay=new Uint8Array(work.length);
 if(knowledge?.available)knowledgeOverlay.set(b64ToBytes(knowledge.flag_mask));
 if(knowledgeRegion){
  knowledgeRegion.pixels.forEach(i=>{knowledgeOverlay[i]=knowledgeOverlay[i]===1?2:3;});
  if(!focusedBounds){
   const [x0,y0,x1,y1]=knowledgeRegion.box;
   focusedBounds=[Math.max(0,x0-3),Math.max(0,y0-3),Math.min(frame.image.width,x1+3),Math.min(frame.image.height,y1+3)];
  }
 }
 const execute=(name:string)=>run(async()=>{
  if(pending&&review){
   const group=review.result.regions[review.focus];
   if(name==="explain_region")return `第 ${review.focus+1} 区共 ${group.pixels.length} 像素。本片灰度${!review.result.intensity_available?"依据不足":group.votes&1?"支持皮层":"超出皮层范围"}；附近邻片${group.votes&2?"可见":"未见"}皮层，配准参考${group.votes&4?"覆盖":"未覆盖"}此区。请对照影像决定是否补入。`;
   if(name==="include_region"||name==="keep_region"){
    decide(review.choices.map((v,i)=>i===review.focus?name==="include_region":v));
    return `第 ${review.focus+1} 区已${name==="include_region"?"补入预览":"保持原状"}。`;
   }
  }
  if(pending&&!["review_cortex","describe_edit"].includes(name))throw new Error("先处理已标出的分歧区，或丢弃预览。");
  if(name==="review_cortex")return reuseBox();
  if(name==="check_anatomy")return executeKnowledge();
  if(name==="explain_knowledge"){
   const region=knowledge?.regions[knowledgeFocus];
   if(!region)throw new Error("请先检查修改依据并选择区域。");
   return explainKnowledgeRegion(region);
  }
  if(name==="neighbor_forward")return neighbor(1);
  if(name==="neighbor_back")return neighbor(-1);
  if(name==="less_add"||name==="less_remove"){
   const code=name==="less_add"?1:2, next=work.slice(), w=frame.image.width;
   let count=0;
   for(let i=0;i<work.length;i++){
    if(delta.colors[i]!==code)continue;
    if(i%w===0||i%w===w-1||[i-w,i+w,i-1,i+1].some(j=>delta.colors[j]!==code)){next[i]=base[i];count++;}
   }
   replace(next);return `已收窄建议区域一像素，撤回 ${count} 个像素。请查看更新后的预览。`;
  }
  if(name==="describe_edit")return `第 ${index+1} 片标签 ${value}，当前建议增加 ${delta.added}、移除 ${delta.removed} 像素。${basis} 请切换“对照修改前”检查边界。`;
  if(name==="select_box"){
   if(!boxEnabled)throw new Error("请在标签 22 的补漏标模式框选，其他操作可使用画笔或橡皮。");
   preferBox.current=true;setTool("box");setShowBefore(false);setBox(null);return "已切换到框选建议。在影像上拖框后可以查看预览。";
  }
  if(name==="select_brush"||name==="select_eraser"){setTool(name==="select_brush"?"brush":"eraser");return "请在预览上直接微调，完成后点击接受。";}
  const m=({correct_add:"add",correct_remove:"remove",correct_boundary:"reshape"} as const)[name as "correct_add"|"correct_remove"|"correct_boundary"];
  if(m)return selectMode(m);throw new Error("当前步骤不支持该操作。");
 });
 const dicePanel=<SliceDicePreview labelId={labelId} index={index} value={value} height={frame.image.height} width={frame.image.width}
   revision={frame.classes.revision} mask={work} version={version} raw={false} busy={busy}/>;
 return <section className="panel"><header><button className="btn" disabled={busy} onClick={()=>dirty||pending?setConfirmExit(true):onClose(index)}>← 返回工作台</button>
 <h1>局部纠错 · 标签 {value}</h1><p>第 {index+1} / {total} 片</p></header>
 {confirmExit&&<p>当前预览还没保存。<button className="btn" onClick={()=>setConfirmExit(false)}>继续修改</button> <button className="btn" onClick={()=>onClose(index)}>丢弃预览并返回</button></p>}
 <div className="guided-edit-grid"><section className="image-stage"><LegacyVolumeViewer endpoint={`${path}/frames?mode=classes`} plane={frame.image.plane} index={requestedIndex??index}
 onSliceChange={next=>click(()=>browse(next))} navigationDisabled={busy||dirty||pending} layer="classes" label={value} labelTransparency={transparency} revision={frame.classes.revision}>
 <SliceViewer pixelAspect={frame.image.spacing_mm[0]/frame.image.spacing_mm[1]} image={requestedIndex===null ? frame.image : null} wl={defaultWL(frame.image)} mask={showBefore?base:work} maskVersion={version} maskFill={highlight.fill} maskLine={highlight.line} maskUnderOverlays showMask editable={!busy&&!showBefore&&!pending&&!((primary||cortex)&&tool==="box"&&dirty)} tool={tool} brushSize={brush}
 label={tool!=="box"||showBefore?undefined:busy?"正在生成预览…":pending?"青色虚线是你的框，黄框是待确认区域":boxFailed&&box?"框已保留，可重试":dirty?(box?"青色虚线是本次框选范围":"请查看本次修改预览"):"在影像上按住并拖出矩形，松开查看建议"}
 orientation={frame.image.orientation} overlays={showBefore?[]:[{labels:delta.colors,palette:{1:[0,225,128,220],2:[255,77,82,220]}},{labels:overlay,palette:{1:[255,165,35,210],2:[250,235,80,245],3:[170,125,225,160]},contour:[{value:2,color:"#fff"}]},...(knowledge?[{labels:knowledgeOverlay,palette:{1:[213,85,255,180] as [number,number,number,number],2:[229,80,255,230] as [number,number,number,number],3:[90,175,255,100] as [number,number,number,number]},contour:[{value:2,color:"#fff"},{value:3,color:"#fff"}]}]:[])]} className="guided-viewer" box={showBefore?null:box} focusBox={showBefore?null:focusedBounds} onBoxChange={selection=>{setBoxFailed(false);setBox(selection);}} onBoxComplete={selection=>click(()=>reviewBox(selection))}
 onPoint={(x,y)=>click(()=>proposePoint(x,y))} onStrokeStart={()=>{resetReview();setKnowledge(null);undo.current=work.slice();}} onStrokeCancel={()=>{if(undo.current)setWork(undo.current.slice());}}
 onStrokeEnd={()=>{for(let i=0;i<labels.length;i++)if(labels[i]&&labels[i]!==value)work[i]=0;setVersion(v=>v+1);}}/></LegacyVolumeViewer>{cortex&&dicePanel}</section>
 <aside className="editor-tools">
 {review&&<CortexEvidencePanel evidence={review.result} choices={review.choices} focus={review.focus} disabled={busy||showBefore}
 onFocus={focus=>setReview({...review,focus})} onChoose={yes=>decide(review.choices.map((v,i)=>i===review.focus?yes:v))}
 onRemaining={local=>decide(review.choices.map((v,i)=>v??(local&&(review.result.regions[i].votes&3)===3)))}
 showWeak={showWeak} onWeak={()=>setShowWeak(!showWeak)}/>}
 {!cortex&&dicePanel}
 <button className="btn btn-primary dice-save" disabled={busy||!dirty||pending||showBefore} onClick={()=>click(accept)}>接受并保存本片修改</button>
 {pending&&dirty&&<button className="btn dice-save" disabled={busy||showBefore} onClick={()=>click(()=>accept(true))}>保存当前建议，其余分歧保持原状</button>}
 {nativeCortex&&<section className="knowledge-review" aria-label="皮层知识复核">
 <strong>皮层知识复核</strong>
 <p>先完成本片增删预览，再检查疑似误补或误删。紫色区域需要人工复查。</p>
 <button className="btn" disabled={busy||!dirty||pending||showBefore} onClick={()=>click(()=>executeKnowledge())}>检查修改依据</button>
 {knowledge&&<><p>{knowledge.available?`需复查：新增 ${knowledge.flagged_added} 像素，移除 ${knowledge.flagged_removed} 像素。`:knowledge.reason}</p>
 {!!knowledge.unavailable_regions&&<p>{knowledge.unavailable_regions} 处依据不足，请人工查看。</p>}
 {knowledgeRegion&&<>
 <label className="field">查看具体修改区域<select aria-label="查看具体修改区域" value={knowledgeFocus} disabled={busy} onChange={e=>setKnowledgeFocus(Number(e.target.value))}>
 {knowledge.regions.map((region,i)=><option key={i} value={i}>第 {i+1} 处 · {region.operation==="add"?"新增":"移除"} {region.size} 像素 · {region.available?`待复查 ${region.flagged}`:"依据不足"}</option>)}
 </select></label>
 <p>黄色框定位当前区域，紫色标出规则建议复查的像素。</p>
 <p style={{whiteSpace:"pre-line"}}>{explainKnowledgeRegion(knowledgeRegion)}</p>
 {knowledgeRegion.flagged>0&&<button className="btn" disabled={busy||showBefore} onClick={()=>{
  const next=work.slice();knowledgeRegion.flagged_pixels.forEach(i=>{next[i]=base[i];});
  replace(next);setNote("已恢复本区域标记的像素。可以再次检查修改依据。");
 }}>只恢复本处标记像素</button>}
 </>}
 {knowledge.available&&(knowledge.flagged_added+knowledge.flagged_removed)>0&&<button className="btn" disabled={busy||showBefore} onClick={()=>{
  const flags=b64ToBytes(knowledge.flag_mask),next=work.slice();
  flags.forEach((v,i)=>{if(v)next[i]=base[i];});replace(next);setNote("已将紫色位置恢复为本片上次保存的轮廓，请检查新的预览。");
 }}>恢复这些位置</button>}
 <p>灰质与白质及脑脊液的交界是复核依据。系统使用局部灰度和邻片标签作近似判断，未分割脑脊液。建议可能有误，请查看影像。</p>
 <a href={knowledge.source} target="_blank" rel="noreferrer">查看 FreeSurfer 边界检查资料</a></>}
 </section>}
 <strong>要怎么改？</strong><div className="drawing-tools">{(Object.keys(modes) as CorrectionMode[]).map(m=><button key={m} className={mode===m?"selected":""} disabled={busy||pending} onClick={()=>setNote(selectMode(m))}>{modes[m]}</button>)}</div>
 {cortex&&<section>{!review&&<p>框住需要检查的一段皮层。助手将对照本片灰度、邻片轮廓和配准后的参考标注。</p>}
 <details><summary>标签与边界依据</summary><p>本项目的标签表将 22 映射为大脑皮层。内缘沿灰白质交界，外缘沿灰质与脑脊液交界，检查脑沟内是否误连。当前 Testseg 的制作流程与人工复核情况待核实。</p><a href="https://freesurfer.net/fswiki/FsTutorial/OutputData_freeview" target="_blank" rel="noreferrer">FreeSurfer 皮层边界检查指南</a></details>
 {!review&&(stored.length>0?<><label>本片历史框<select value={boxId} disabled={busy} onChange={e=>setBoxId(Number(e.target.value))}>{stored.map(({id,box:b,created_at})=><option key={id} value={id}>{new Date(created_at).toLocaleString("zh-CN",{hour12:false})} · {Math.round(b[2]-b[0])} × {Math.round(b[3]-b[1])} 像素</option>)}</select></label>
 <button className="btn" disabled={busy||dirty} onClick={()=>click(reuseBox)}>用选中的历史框复核</button></>:<p>{historyError}</p>)}</section>}
 <p>{tool==="point"?pointHint(mode):tool==="box"&&primary?"框住一整处疑似错分，松开查看绿色补入、红色移除。其他标签保持原样。":!boxEnabled?"使用画笔或橡皮直接修改当前类别，其他类别受保护。":mode==="reshape"?"框住需要重画的边界，框内用模型候选重画。也可以先擦掉偏出的一侧，再补上缺的一侧。":mode==="add"?"圈住漏掉的部分，或用画笔指出要补的位置。":"圈住多画的部分，或用橡皮擦掉多余区域。"}</p>
 <div className="drawing-tools">{([...(pointAvailable&&mode!=="reshape"?[["point",pointEngine==="multiverseg"?"点选纠错 · MultiverSeg":"点选纠错 · nnInteractive"]]:[]),...(boxEnabled?[["box",primary?"框选纠错 · MultiverSeg":cortex?"画框补漏":"框选建议"]]:[]),["brush","画笔"],["eraser","橡皮"],["pan","平移"]] as [Tool,string][]).map(([t,n])=><button key={t} disabled={busy||pending} className={tool===t?"selected":""} onClick={()=>{preferBox.current=t==="box";setBox(null);setTool(t);setShowBefore(false);if(t==="point")setNote(pointHint(mode));if(t==="box")setNote("在影像上框一次，松开后查看建议。");}}>{n}</button>)}</div>
 {boxFailed&&box&&tool==="box"&&!dirty&&!review&&<button className="btn" disabled={busy||showBefore} onClick={()=>click(()=>reviewBox(box))}>重试这个框</button>}
 {primary&&tool==="box"&&mode==="reshape"&&<button className="btn" disabled={busy||dirty||showBefore} onClick={()=>click(()=>reviewBox([0,0,frame.image.width,frame.image.height]))}>预览整片边界</button>}
 <details hidden={!primary||!alternate||mode!=="remove"||tool!=="point"}><summary>比较另一种去多标建议</summary><label>点选模型<select aria-label="点选模型" disabled={busy||dirty} value={pointEngine} onChange={e=>{setPointEngine(e.target.value as typeof pointEngine);setNote("请点一下需要去除的位置。");}}><option value="multiverseg">MultiverSeg（默认）</option><option value="nninteractive">nnInteractive（三维）</option></select></label></details>
 <label>笔刷大小 {brush}<input type="range" min={1} max={12} value={brush} onChange={e=>setBrush(Number(e.target.value))}/></label>
 <p role="status">{busy?"正在生成或保存结果…":note}</p><button className="btn" aria-pressed={showBefore} onClick={()=>setShowBefore(v=>!v)}>{showBefore?"返回修改预览":"对照修改前"}</button><p>亮蓝色为当前标签 · 绿色新增 {delta.added} 像素 · 红色移除 {delta.removed} 像素</p>
 <label className="imaging-transparency">标注透明度<input aria-label="标注透明度" type="range" min={0} max={100} step={1} value={transparency} onChange={e=>setTransparency(e.target.valueAsNumber)}/><span>{transparency}%</span></label>
 <button className="btn" disabled={busy||pending||!undo.current} onClick={()=>{if(undo.current)replace(undo.current.slice());}}>撤销上一步</button>
 <button className="btn" disabled={busy||(!dirty&&!review)} onClick={()=>{replace(base);setBox(null);undo.current=null;setNote("已丢弃本片预览。");}}>丢弃预览</button>
 {example&&<section><label>延续第 {example.image.slice_index+1} 片标签 {value} 的修改
 <select value={scope} disabled={busy||dirty||pending} onChange={e=>setScope(e.target.value as typeof scope)}>
 <option value="all">本片累计修改（相对初稿）</option>{example.lastDelta&&<option value="last">仅最近一次保存</option>}</select></label>
 <p>先预览邻片，确认后保存。</p>{([-1,1]).map(step=><button key={step} className="btn" disabled={busy||dirty||pending||example.image.slice_index+step<0||example.image.slice_index+step>=total} onClick={()=>click(()=>neighbor(step))}>预览{step<0?"前":"后"}一片</button>)}</section>}
 <AnnotationAssistant context={{stage:"correction",method,dataset_id:datasetId,selected_class:value,slice_index:index,dirty,cortex_review:cortex,knowledge_review:nativeCortex,knowledge_result:!!knowledgeRegion,pending_regions:pending}} execute={execute} disabled={busy||showBefore}/>
 {history.length>0&&<details><summary>已接受的修改</summary>{history.map((msg,i)=><p key={i}>{msg}</p>)}</details>}</aside></div></section>;
}

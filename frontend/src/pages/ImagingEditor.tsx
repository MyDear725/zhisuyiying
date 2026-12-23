import { workspaceFetch } from "../lib/api";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { HugeiconsIcon } from "@hugeicons/react";
import { BrushIcon, EraserIcon, LassoTool01Icon } from "@hugeicons/core-free-icons";
import { api, ApiError, getRole, newRequestId } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import { base, compose, decodeRegion, draftBoxes, intents, message, methodTitle, patch, planes, priorComparison, type Box, type DecodedRegion,
  type FrameQuery, type HistoryItem, type ImagingRun, type ImagingTask, type Intent, type LoadedFrame, type Preview,
  type Score, type SliceKey, type Version } from "../lib/imaging";
import { ImagingFrame, useFrame, type NativeFrames } from "../components/ImagingFrame";
import type { PlaneIndices, VolumePlane } from "../components/VolumeViewer";
import { labelColor } from "../lib/volumeLabels";
import { useLabelTransparency } from "../lib/useLabelTransparency";
import { ImagingEvidence, SelectionScore } from "../components/ImagingEvidence";
import type { Overlay, Tool } from "../components/SliceViewer";
import { reviewCommand, type ReviewAction } from "../lib/reviewCommand";
import type { OpenVersion } from "./ImagingStart";
import { OursLearning } from "../components/OursLearning";

export interface Neighbor {source:string;box:Box;intent:ReviewAction;instruction?:string;advice?:string}
interface ModelAnswer {
  reply:string; action:ReviewAction|"none"; model:string; request_id:string|null; base_revision:number; views:string[];
  edit_plan?:{operation:string;bbox:Box;radius_px:number|null;direction:string;reason:string;component_ids:string[];region_ids:string[]}|null;
  execution?:{status:string;reason?:string;added_pixels?:number;removed_pixels?:number;blocked_pixels?:number};
  preview?:Preview;
}
const planTitles:Record<string,string>={paint:"按模型指定轮廓修改",expand:"按指定幅度加宽",shrink:"按指定幅度收窄",delete_component:"删除指定标注块",apply_regions:"应用指定候选"};
const directionTitles:Record<string,string>={all:"各方向",left:"图上左侧",right:"图上右侧",top:"图上上侧",bottom:"图上下侧"};
interface SavedSource {id:string;box:Box;intent:ReviewAction;index:number;plane:string;label:number;instruction?:string;advice?:string}
const rules={1:[72,220,164,150],2:[228,92,154,150],3:[255,165,55,175],4:[176,129,255,170]} as Overlay["palette"];
const outlines=[{value:1,color:"#7dffd2"},{value:2,color:"#ff9ac6"},{value:3,color:"#ffb73d"},{value:4,color:"#c9a7ff"}];

export function EditorSelectors({location,indices,locked,allLabels,labels,nativeFrames,navigate,setAllLabels}:{
  location:SliceKey; indices:PlaneIndices; locked:boolean; allLabels:boolean; labels:Record<string,string>;
  nativeFrames?:NativeFrames; navigate:(where:SliceKey)=>void; setAllLabels:(all:boolean)=>void;
}){
  return <div className="imaging-fields imaging-context"><label className="field">编辑切面<select aria-label="切面" disabled={locked} value={location.plane} onChange={e=>navigate({...location,plane:e.target.value,slice_index:indices[e.target.value as VolumePlane] ?? nativeFrames?.[e.target.value as VolumePlane].slice_index})}>
      {Object.entries(planes).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label>
      <label className="field">修正类别<select aria-label="修正类别" disabled={locked} value={allLabels?"all":location.label_value} onChange={e=>{
        if(e.target.value==="all"){setAllLabels(true);return;}
        setAllLabels(false);navigate({...location,label_value:Number(e.target.value)});
      }}>
      <option value="all">全部标签（只读）</option>
      {Object.entries(labels).filter(([id])=>Number(id)>0).map(([id,n])=><option key={id} value={id}>{id} · {n}</option>)}</select></label></div>;
}

export interface TeamSlice {
  scope:string;
  path?:string;
  loader:typeof import("../lib/imaging").fetchFrame;
  guard:{expected_lock_version:number;expected_revision:number;label_version_id:Version};
  editable:boolean; vision:boolean;
  save:(diff:Uint8Array)=>Promise<void>;
  accept:(previewId:string,regionIds:string[],requestId:string,
    patches:{manual_add:ReturnType<typeof patch>;manual_remove:ReturnType<typeof patch>})=>Promise<void>;
  focus?:Box;
  focusKind?:"return"|"question";
  question?:{box?:Box;onBox:(b:Box)=>void;title?:string};
  controls:React.ReactNode;
  versions:React.ReactNode;
}
interface EditProps {
  team?:TeamSlice;
  ours:boolean; onOpen:OpenVersion;
  indices:PlaneIndices; onBrowse:(plane:VolumePlane,index:number)=>void; nativeFrames:NativeFrames;
  privateCase:boolean; pending:boolean; switchingContext:boolean; allLabels:boolean; labels:Record<string,string>; requestedIndex?:number;
  frame:LoadedFrame; query:FrameQuery; neighbor:Neighbor|null; lastSource:SavedSource|null;
  onNavigate:(next:SliceKey,neighbor?:Neighbor)=>void; onSaved:(source:SavedSource|null,next:boolean)=>void;
  onRefresh:()=>void; history:HistoryItem[]; historyError:string; onReopen:(version:Version)=>void; onLock:(locked:boolean)=>void;
  direct:boolean; onDirect:(value:boolean)=>void; onDirty:(value:boolean)=>void;
}
export function EditSlice({team,frame,query,neighbor,lastSource,onNavigate,onSaved,onRefresh,history,historyError,onReopen,onLock,direct,onDirect,onDirty,ours,onOpen,
  indices,onBrowse,nativeFrames,privateCase,pending,switchingContext,allLabels,labels,requestedIndex}:EditProps) {
  const [box,setBox]=useState<Box|null>(neighbor?.box ?? frame.last_review_box ?? null);
  const infant=!!frame.infant_review;
  const canAssist=team ? !!team.path && team.editable : !frame.completed;
  const canAsk=!team || team.vision;
  const asking=team?.question;
  const initialBoxes=useMemo(()=>draftBoxes(frame,query),[frame,query.label_value]);
  const [boxIndex,setBoxIndex]=useState(0);
  const [intent,setIntent]=useState<ReviewAction>(neighbor?.intent ?? "add");
  const [instruction,setInstruction]=useState(neighbor?.instruction??"");
  const [assistantReply,setAssistantReply]=useState("");
  const [modelAnswer,setModelAnswer]=useState<(ModelAnswer & {question:string})|null>(null);
  const modelRequestPending=useRef(false);
  const [consentRequest,setConsentRequest]=useState<{roi:Box|null;text:string;advice?:string}|null>(null);
  const [drawing,setDrawing]=useState(false);
  const [tool,setTool]=useState<Tool>(direct?"brush":"box");
  const [brushSize,setBrushSize]=useState(5);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [regions,setRegions]=useState<DecodedRegion[]>([]);
  const selectable=useMemo(()=>regions.filter(r=>r.add.some(Boolean)||r.remove.some(Boolean)),[regions]);
  const [selected,setSelected]=useState<string[]>([]);
  const [focus,setFocus]=useState("");
  const [brush,setBrush]=useState(()=>new Uint8Array(frame.saved.length));
  const [previousStroke,setPreviousStroke]=useState<Uint8Array|null>(null);
  const rebaseBrush=useRef<{edits:Uint8Array;oldKey:string}|null>(null);
  const brushKey=[team?"zsyy.team-pending/"+team.scope:"zsyy.manual-pending",query.label_version_id,query.plane,frame.slice_index,query.label_value,frame.revision].join("/");
  const dirty=direct && brush.some(Boolean);
  const [comparison,setComparison]=useState("step");
  const [showMask,setShowMask]=useState(true);
  const [transparency,setTransparency]=useLabelTransparency();
  function updateTransparency(value:number) {
    setTransparency(value);
    if(!allLabels) setShowMask(true);
  }
  const [busy,setBusy]=useState("");
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const panelRef=useRef<HTMLElement|null>(null);
  function reveal(selector:string,auto=false){
    const panel=panelRef.current;
    const target=panel?.querySelector(selector);
    if(!panel||!target)return;
    if(panel.scrollHeight>panel.clientHeight+1){
      panel.scrollTop+=target.getBoundingClientRect().top-panel.getBoundingClientRect().top-54;
    }else if(!auto)target.scrollIntoView({block:"start"});
  }
  useEffect(()=>{
    if(!team)return;
    if(consentRequest)reveal(".imaging-consent",true);
    else if(preview)reveal(selectable.length?".team-accept":".imaging-results",true);
  },[preview,consentRequest]);
  const [stale,setStale]=useState(false);
  const [scoreRetry,setScoreRetry]=useState(0);
  const [evaluation,setEvaluation]=useState<{key:string;score?:Score;error?:string}>({key:""});
  const mounted=useRef(true);
  const generation=useRef(0);
  const mutation=useRef(false);
  const retry=useRef<{key:string;id:string}|null>(null);
  const [restore,setRestore]=useState("");
  const versionPath=base+"/imaging/versions/"+encodeURIComponent(query.label_version_id!);
  const readonly=team?!team.editable:!!frame.completed;
  useEffect(()=>{
    if(!dirty)return;
    const warn=(event:BeforeUnloadEvent)=>{event.preventDefault();event.returnValue="";};
    window.addEventListener("beforeunload",warn);
    return ()=>window.removeEventListener("beforeunload",warn);
  },[dirty]);
  function cacheBrush(next:Uint8Array){
    try {
      if(next.some(Boolean))sessionStorage.setItem(brushKey,bytesToB64(next));
      else sessionStorage.removeItem(brushKey);
    } catch {setNotice("本标签页未能暂存笔迹，请先保存本片。");}
  }
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;generation.current++;};},[]);
  const composed=useMemo(()=>compose(frame,regions,selected,brush),[frame,regions,selected,brush]);
  const changed=composed.mask.some((value,i)=>value!==frame.saved[i]);
  const pendingEdit=!allLabels && (drawing || dirty || (!!team && !!busy) || (!!preview && (changed || brush.some(Boolean))));
  useEffect(()=>{onDirty(pendingEdit);return ()=>onDirty(false);},[pendingEdit,onDirty]);
  const scratch=useMemo(()=>composed.mask.slice(),[composed]);
  const prior=useMemo(()=>priorComparison(preview,frame),[preview,frame]);
  const inspecting=infant && comparison==="step" && !selected.includes(focus) && !brush.some(Boolean)
    ?regions.find(r=>r.region_id===focus):undefined;
  const overlay=useMemo(()=>{
    if(comparison==="prior" && prior)return [{labels:prior.changed,palette:rules,contour:outlines}];
    const original=comparison==="initial" && frame.initial ? frame.initial : frame.saved;
    const result=comparison==="initial" ? frame.saved : composed.mask;
    const labels=new Uint8Array(original.length);
    for(let i=0;i<labels.length;i++) {
      if(comparison==="step" && composed.conflicts[i]) labels[i]=3;
      else if(result[i]!==original[i]) labels[i]=result[i]?1:2;
    }
    if(inspecting){
      const [x0,y0,x1,y1]=inspecting.bbox;
      let j=0;
      for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++,j++){
        if(inspecting.add[j]||inspecting.remove[j])labels[y*frame.width+x]=4;
      }
    }
    return [{labels,palette:rules,contour:outlines}];
  },[comparison,frame,composed,prior,inspecting]);
  const selection=useMemo(()=>preview ? {preview_id:preview.preview_id,expected_revision:preview.base_revision,
    accepted_region_ids:selected,manual_add:patch(brush,frame.width,1),manual_remove:patch(brush,frame.width,2)} : null,[preview,selected,brush,frame.width]);
  const selectionKey=JSON.stringify(selection);
  const scored=evaluation.key===selectionKey?evaluation.score ?? null:null;
  useEffect(()=>{
    if(team || !selection || stale)return;
    let current=true;
    const timer=setTimeout(()=>{
      api.post<Score>(base+"/corrections/score",selection).then(score=>{if(current)setEvaluation({key:selectionKey,score});})
        .catch(e=>{if(current){setEvaluation({key:selectionKey,error:message(e)});if(e instanceof ApiError && [409,410].includes(e.status))setStale(true);}});
    },120);
    return ()=>{current=false;clearTimeout(timer);};
  },[selectionKey,scoreRetry,stale]);
  function discard(nextTool:Tool=direct?"brush":"box") {
    setConsentRequest(null);
    setModelAnswer(null);
    setAssistantReply("");
    generation.current++;setBusy("");setPreview(null);setRegions([]);setSelected([]);setFocus("");setComparison("step");setBrush(new Uint8Array(frame.saved.length));
    setEvaluation({key:""});setStale(false);setTool(nextTool);setRestore("");setPreviousStroke(null);
  }
  function showCandidates(response:Preview) {
    if(response.base_revision!==frame.revision)throw new Error("预览对应的标注已变化，请刷新后再框选。");
    const candidates=response.regions.map(r=>decodeRegion(r,frame.width,frame.height));
    // Ordinary box corrections have no ranking. Preview usable changes immediately,
    // while respecting an explicit empty recommendation or unranked infant candidates.
    const ids=response.recommended_ids??(team&&!infant
      ?candidates.filter(r=>r.add.some(Boolean)||r.remove.some(Boolean)).map(r=>r.region_id):[]);
    onDirect(false);setTool("box");setShowMask(true);setComparison("step");
    setPreview(response);setRegions(candidates);setSelected(ids);
    setFocus(ids[0]??(response.run_mode==="infant_local"?candidates[0]?.region_id:"")??"");setEvaluation({key:""});
  }
  async function localCandidates(roi:Box,requested:ReviewAction,source?:string) {
    if(!canAssist||dirty||busy||stale||modelRequestPending.current)return;
    if(brush.some(Boolean)){setNotice("请先保存或丢弃本次笔迹，再重新框选。");return;}
    const id=++generation.current;
    setIntent(requested);
    modelRequestPending.current=true;
    setBusy("preview");setConsentRequest(null);setModelAnswer(null);setAssistantReply("");
    setBox(roi);setPreview(null);setSelected([]);setRegions([]);setFocus("");setEvaluation({key:""});
    setError("");setNotice("");setComparison("step");
    try {
      const request={slice_index:frame.slice_index,plane:query.plane,label_value:query.label_value,box:roi,
        intent:requested==="widen"?"add":requested==="remove_component"?"remove":requested,
        edit_goal:requested==="widen"||requested==="remove_component"?requested:undefined};
      const response=team ? await api.post<Preview>(team.path+"/preview",{...team.guard,...request,source_edit_id:source})
        : await api.post<Preview>(base+"/corrections/preview",{...query,...request,
            expected_revision:frame.revision,source_edit_id:source,mode:"local",consent_external:false});
      if(!mounted.current||id!==generation.current)return;
      showCandidates(response);
    } catch(e) {
      if(mounted.current&&id===generation.current){
        setError("本地候选生成失败。"+message(e));
        if(e instanceof ApiError && [409,410].includes(e.status))setStale(true);
      }
    } finally {
      if(mounted.current&&id===generation.current){modelRequestPending.current=false;setBusy("");}
    }
  }
  async function requestModelForBox(roi:Box,requested:ReviewAction,explicitChoice=false,source?:string) {
    if(infant||team)return localCandidates(roi,requested,source);
    const defaults:Record<ReviewAction,string>={add:"请根据影像判断框内当前类别的漏标区域，并给出明确补画轮廓。",
      remove:"请根据影像判断框内当前类别的多余标注，并给出明确擦除轮廓。",
      reshape:"请根据影像和当前标注判断框内边界需要如何修正，明确给出需要新增和删除的轮廓。",
      widen:"请判断并将框内指定轮廓加宽一像素，明确位置。",
      remove_component:"请判断并移除框内需要删除的独立标注块，明确选择编号，保留其他标注。"};
    const text=explicitChoice?defaults[requested]:instruction.trim()||neighbor?.instruction||defaults[requested];
    await askModel(roi,text,modelAnswer?.reply??neighbor?.advice);
  }
  const sessionKey=[query.plane,frame.slice_index,query.label_value,allLabels].join("/");
  const session=useRef(sessionKey);
  useLayoutEffect(()=>{
    if(session.current!==sessionKey){
      session.current=sessionKey;
      setBox(neighbor?.box ?? frame.last_review_box ?? null);setBoxIndex(0);setDrawing(false);
      setIntent(neighbor?.intent ?? "add");setInstruction(neighbor?.instruction ?? "");setNotice("");
      modelRequestPending.current=false;retry.current=null;rebaseBrush.current=null;
    }
    modelRequestPending.current=false;discard();setError("");
    if(readonly || allLabels)return;
    if(rebaseBrush.current){
      const {edits,oldKey}=rebaseBrush.current;
      rebaseBrush.current=null;
      const remaining=edits.slice();
      for(let i=0;i<remaining.length;i++){
        if(frame.protected?.[i] || (remaining[i]===1 && frame.saved[i]) || (remaining[i]===2 && !frame.saved[i]))remaining[i]=0;
      }
      onDirect(true);setTool("brush");setBrush(remaining);cacheBrush(remaining);
      try{if(oldKey!==brushKey)sessionStorage.removeItem(oldKey);}catch{/* The new revision uses its own recovery key. */}
      setNotice(remaining.some(Boolean)?"已将可用笔迹叠加在最新修订上。请核对后保存。":"最新修订已包含这些笔迹，或对应像素已受其他类别保护。");
      return;
    }
    try{
      const saved=sessionStorage.getItem(brushKey);
      if(saved){
        const edits=b64ToBytes(saved);
        if(edits.length===frame.saved.length && edits.every(v=>v<=2)){
          onDirect(true);setTool("brush");setBrush(edits);setNotice("已恢复本标签页中尚未保存的笔迹。");
        }
      }
    }catch{/* Optional local recovery; the server version remains readable. */}
  },[frame,sessionKey]);
  useEffect(()=>{
    const timer=setTimeout(()=>{if(neighbor && !readonly && !allLabels && !pending)void requestModelForBox(neighbor.box,neighbor.intent,false,neighbor.source);},0);
    return ()=>clearTimeout(timer);
  },[sessionKey]);
  function strokeEnd(changed:boolean) {
    if(!changed)return;
    if(readonly||(!direct && !box))return;
    const next=brush.slice();
    const [x0,y0,x1,y1]=direct?[0,0,frame.width,frame.height]:box!;
    for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++){
      const i=y*frame.width+x;
      if(scratch[i]!==composed.mask[i] && !frame.protected?.[i])
        next[i]=direct && scratch[i]===frame.saved[i] ? 0 : scratch[i]?1:2;
    }
    if(direct){setNotice("");cacheBrush(next);setPreviousStroke(brush);}
    setBrush(next);
  }
  function chooseDirect(next:Tool){
    if(!direct){
      if(preview && changed && !window.confirm("丢弃当前助手预览，切换为直接手绘？"))return;
      discard(next);setBox(null);onDirect(true);setNotice("");
    }
    setTool(next);setShowMask(true);setComparison("step");
  }
  function chooseReview(){
    if(dirty)return false;
    if(infant&&brush.some(Boolean)){setNotice("请先保存或丢弃本次笔迹，再重新框选。");return false;}
    onDirect(false);setTool("box");setComparison("step");return true;
  }
  function toggleCandidate(id:string) {
    setSelected(ids=>ids.includes(id)?ids.filter(i=>i!==id):[...ids,id]);
    if(infant){setComparison("step");setFocus(selected.includes(id)?"":id);}
  }
  function localCommand(){
    const command=reviewCommand(instruction);
    if(command==="clarify"){setNotice("请指定补漏标、去多标、加宽、修边界或保持原样。");return;}
    if(command==="explain"){setNotice(preview?.reason||"先框选需要检查的位置，再查看逐处建议的依据。");return;}
    if(command==="keep"){discard();setNotice("已丢弃本次预览。");return;}
    if(!chooseReview())return;
    setIntent(command);
    const roi=box??team?.focus;
    if(roi)void localCandidates(roi,command);
    else setNotice("请在主切面拖框，松开后生成修改预览。");
  }
  async function askModel(roi:Box|null=box??team?.focus??null,expertText=instruction,previousAdvice=modelAnswer?.reply,consented=false){
    if(!canAssist||!canAsk||(infant&&!roi))return;
    const selecting=infant&&!!roi;
    if(selecting){
      if(!preview||!regions.length)return;
      if(!expertText.trim())expertText="请结合当前目标、框内影像及邻片逐项复核候选。仅选择有依据的修改，证据不足时请保留原样。";
    }
    if(dirty||busy||stale||modelRequestPending.current||!expertText.trim())return;
    if(brush.some(Boolean)){setNotice("请先保存或放弃当前笔迹，再发送新的修改指令。");return;}
    if((privateCase||infant) && !consented){
      setConsentRequest({roi,text:expertText.trim(),advice:previousAdvice});
      return;
    }
    setConsentRequest(null);
    const sourcePreview=JSON.stringify(roi)===JSON.stringify(box)?preview?.preview_id:undefined;
    modelRequestPending.current=true;
    const id=++generation.current;
    const question=expertText.trim();
    if(!selecting){setBox(roi);setPreview(null);setRegions([]);setSelected([]);setFocus("");setEvaluation({key:""});}
    setBusy("ask");setModelAnswer(null);setAssistantReply("");setError("");setNotice("");
    try{
      const request={plane:query.plane,label_value:query.label_value,slice_index:frame.slice_index,
        box:roi??undefined,preview_id:sourcePreview,message:question,previous_advice:selecting?undefined:previousAdvice?.slice(0,2000),consent_external:!(privateCase||infant) || consented};
      const answer=team ? await api.post<ModelAnswer>(team.path+"/ask",{...team.guard,...request})
        : await api.post<ModelAnswer>(base+"/corrections/ask",{...query,...request,expected_revision:frame.revision});
      if(!mounted.current||id!==generation.current)return;
      if(answer.base_revision!==frame.revision)throw new Error("回复对应的标注修订已变化，请刷新后再问。");
      if(selecting){
        if(answer.preview?.run_mode!=="infant_vision")throw new Error("未收到有效的候选复核结果。");
        showCandidates(answer.preview);
        setModelAnswer({...answer,question});
        return;
      }
      setModelAnswer({...answer,question});
      if(answer.execution)setAssistantReply(answer.execution.reason ?? "");
      // The server preview is the executed model plan. Never reinterpret prose or rerun a different local rule.
      if(!answer.preview || !answer.edit_plan || answer.action==="none"){
        setNotice("本次未生成修改，当前显示已保存标注；不会改用本地算法。");
        return;
      }
      const response=answer.preview;
      if(response.base_revision!==frame.revision)throw new Error("模型预览对应的修订已变化，请刷新后再问。");
      const candidates=response.regions.map(r=>decodeRegion(r,frame.width,frame.height));
      onDirect(false);setTool("box");setIntent(answer.action);
      setBox(answer.edit_plan.bbox);setPreview(response);setRegions(candidates);
      setSelected(candidates.filter(r=>r.add.some(Boolean)||r.remove.some(Boolean)).map(r=>r.region_id));
      setFocus(candidates[0]?.region_id??"");setShowMask(true);setComparison("step");
      setBrush(new Uint8Array(frame.saved.length));setEvaluation({key:""});
      setNotice(candidates.length?"模型指定的修改已显示为预览，确认后才会保存。":"本次没有修改像素，请查看执行说明。");
    }catch(e){
      if(mounted.current&&id===generation.current){
        setAssistantReply((selecting?"视觉复核未完成，已保留原有候选及勾选。":"模型 API 调用未完成，本次未生成修改，也没有改用本地算法。")+message(e));
        if(e instanceof ApiError && (e.status===409||e.status===410))setStale(true);
      }
    }finally{if(mounted.current&&id===generation.current){modelRequestPending.current=false;setBusy("");}}
  }
  function requestId(key:string) {
    if(retry.current?.key!==key) retry.current={key,id:newRequestId()};
    return retry.current.id;
  }
  async function action(label:string,fn:()=>Promise<void>) {
    if(mutation.current)return;
    mutation.current=true;onLock(true);setBusy(label);setError("");setNotice("");
    try{await fn();}catch(e){if(mounted.current){
      const conflict=e instanceof ApiError && [409,410].includes(e.status);
      setError(label==="manual-save" && conflict?"保存前版本发生变化。可以将本片笔迹叠加在最新修订上重新核对。":message(e));
      if(conflict)setStale(true);
    }}
    finally{mutation.current=false;onLock(false);if(mounted.current)setBusy("");}
  }
  function saveTeam(next:boolean) {
    if(!team?.editable || !changed || stale || pending || busy)return;
    void action("team-save",async()=>{
      if(selection && selected.length){
        const ids=regions.filter(r=>selected.includes(r.region_id)).map(r=>r.region_id);
        const {preview_id,manual_add,manual_remove}=selection;
        await team.accept(preview_id,ids,requestId(selectionKey),{manual_add,manual_remove});
      }else{
        await team.save(composed.mask.map((v,i)=>v===frame.saved[i]?0:v?1:2));
      }
      if(!mounted.current)return;
      cacheBrush(new Uint8Array(0));discard();onDirty(false);
      setNotice("已保存第 "+(frame.slice_index+1)+" 片的修改。");
      onSaved(null,next);
    });
  }
  function saveManual(next:boolean){
    if(!direct || !dirty || stale || readonly)return;
    if(team)return saveTeam(next);
    void action("manual-save",async()=>{
      const add=patch(brush,frame.width,1),remove=patch(brush,frame.width,2);
      const body={expected_revision:frame.revision,plane:query.plane,slice_index:frame.slice_index,label_value:query.label_value,
        ...(add?{manual_add:add}:{}),...(remove?{manual_remove:remove}:{})};
      await api.post(versionPath+"/manual-edits",{...body,request_id:requestId(JSON.stringify(body))});
      if(!mounted.current)return;
      const clear=new Uint8Array(frame.saved.length);cacheBrush(clear);setBrush(clear);setPreviousStroke(null);onDirty(false);
      setNotice("已保存第 "+(frame.slice_index+1)+" 片的手绘修改。");onSaved(null,next);
    });
  }
  function save(next:boolean) {
    if(team)return saveTeam(next);
    if(!selection || !scored || !box)return;
    void action("save",async()=>{
      const body={...selection,...(scored.mask_digest?{mask_digest:scored.mask_digest}:{})};
      const result=await api.post<{edit_id?:string;revision:number;mask_digest?:string}>(base+"/corrections/accept",{...body,request_id:requestId(JSON.stringify(body))});
      if(!mounted.current)return;
      const id=result.edit_id;
      onSaved(id?{id,box,intent,index:frame.slice_index,plane:query.plane,label:query.label_value,instruction:modelAnswer?.question??instruction,advice:modelAnswer?.reply}:null,next);
      if(result.mask_digest && scored.mask_digest && result.mask_digest!==scored.mask_digest) throw new Error("保存回执与评分摘要不一致，请核查修订历史。");
      setNotice("切片修改已保存。");
    });
  }
  function propagate(delta:number) {
    if(!lastSource)return;
    onNavigate({...query,slice_index:frame.slice_index+delta},{source:lastSource.id,box:lastSource.box,intent:lastSource.intent==="remove_component"?"remove":lastSource.intent,instruction:lastSource.instruction,advice:lastSource.advice});
  }
  const sourceMatches=lastSource && lastSource.index===frame.slice_index && lastSource.label===query.label_value && lastSource.plane===query.plane;
  const blocked=!!busy || !!asking || (readonly && !canAssist);
  const canSave=!readonly && !blocked && !pending && !stale && (!!team || !!scored) && changed;
  const wholePreview=preview?.slice_context?.roi?.edit_goal==="remove_component";
  function editableNav(title:string,selector:string,shown:boolean){
    return shown&&<button type="button" onClick={()=>reveal(selector)}>{title}</button>;
  }
  return <div className="imaging-edit-grid"><nav className="imaging-jump" aria-label="编辑器区段"><a href="#annotation-image">查看影像</a><a href="#annotation-tools">标注工具</a></nav><div id="annotation-image" className="imaging-preview" tabIndex={-1}>
    <ImagingFrame preview scopedLoader={team?.loader} surfacePath={team?.path ? team.path+"/surface" : undefined} frame={frame} query={query} allLabels={allLabels} requestedIndex={requestedIndex} onSlice={i=>onNavigate({...query,slice_index:i})} navLocked={mutation.current || pendingEdit || switchingContext || !!asking || (!!team && !!busy)}
      onPlane={(plane,i)=>onNavigate({...query,plane,slice_index:i})} indices={indices} onBrowse={onBrowse} nativeFrames={nativeFrames}
      tool={asking?"box":comparison==="step" && (!readonly||tool==="box")?tool:"pan"}
      box={allLabels?null:asking?asking.box:box} focus={allLabels||asking?null:regions.find(r=>r.region_id===focus)?.bbox??(!box?team?.focus:null)}
      disabled={(!asking && blocked) || stale || pending || allLabels} brushSize={brushSize}
      mask={comparison==="initial"?frame.saved:scratch} showMask={showMask} labelTransparency={transparency} overlays={allLabels?undefined:overlay}
      onBox={b=>{if(asking){asking.onBox(b);return;}if(!infant)setBox(b);void requestModelForBox(b,intent);}} onStrokeStart={()=>setDrawing(true)}
      onStrokeEnd={changed=>{setDrawing(false);strokeEnd(changed);}} onStrokeCancel={()=>{setDrawing(false);scratch.set(composed.mask);}}>
      {!allLabels && <div className="imaging-legend"><span className="legend-current">
        ◯ 当前类别 · {query.label_value}</span><span>＋ 新增</span><span>− 删除</span><span>◇ 保护冲突</span>{inspecting&&<span style={{color:"#7546ac"}}>紫色 · {focus} 未勾选</span>}{comparison==="prior" && <span>◇ 先验差异 {prior?.count} 像素</span>}</div>}
    </ImagingFrame>
    <div hidden={allLabels} ref={el=>{if(el)el.inert=pending;}}>
    <div className="panel imaging-comparison"><label className="field">差异基准<select value={comparison} onChange={e=>setComparison(e.target.value)}>
      <option value="step">已保存 → 当前预览</option><option value="initial" disabled={!frame.initial}>初稿 → 当前保存版</option><option value="prior" disabled={!prior}>开启与关闭先验的差异位置</option></select></label>
      <label><input type="checkbox" checked={showMask} onChange={e=>setShowMask(e.target.checked)}/> 高亮当前类别</label></div>
    {team?team.versions:<details className="panel imaging-history"><summary>修订历史与回退 · 当前 r{frame.revision}</summary>
      {historyError && <p role="alert">{historyError}</p>}
      <p>恢复所选版本会新增一条修订。</p><label className="field">历史修订<select value={restore} onChange={e=>setRestore(e.target.value)}><option value="">选择要恢复的修订</option>
        {[...new Set([0,...history.map(row=>row.revision)])].filter(v=>v<frame.revision).sort((a,b)=>b-a).map(rev=>{
          const row=history.find(h=>h.revision===rev);
          return <option key={rev} value={rev}>r{rev}{row?.slice_index!=null && row.slice_index>=0?" · 第 "+(row.slice_index+1)+" 片 · 标签 "+row.label_value:" · 初稿"}</option>;})}</select></label>
      <button className="btn" disabled={blocked || dirty || restore===""} onClick={()=>action("restore",async()=>{
        await api.post(versionPath+"/restore",{expected_revision:frame.revision,revision:Number(restore),request_id:requestId("restore/"+frame.revision+"/"+restore)});
        if(mounted.current)onSaved(null,false);
      })}>回退到所选修订</button></details>}
    </div>
  </div><aside className="editor-tools imaging-controls" id="annotation-tools" tabIndex={-1}
    ref={el=>{panelRef.current=el;if(el)el.inert=pending;}}>
    {team&&canAssist&&!allLabels&&<nav className="team-shortcuts" aria-label="工具导航">
      {editableNav("手绘",".imaging-manual-tools",!readonly)}
      {editableNav("Agent 复核","#agent-review",true)}
      {editableNav("疑问与交接",".team-handoff",true)}
    </nav>}
    <h2>{allLabels?"全部标签":asking?(asking.title??"框选提问"):readonly?(team?"已提交的标注":"已完成的标注"):direct?"手动勾画":"单框纠错"}</h2>
    <label className="imaging-transparency" title="向右拖动让切片上的标注变淡，100% 时隐藏标注">
      标注透明度
      <input type="range" min={0} max={100} step={1} value={transparency}
        aria-label="标注透明度" aria-valuetext={transparency+"%"}
        onChange={e=>updateTransparency(e.currentTarget.valueAsNumber)}/>
      <span aria-hidden="true">{transparency}%</span>
    </label>
    {allLabels ? <><p>选择具体的修正类别即可编辑该类标注。</p>
      <div className="imaging-label-key"><div>{Object.entries(labels).filter(([id])=>Number(id)>0).map(([id,name])=>
        <span key={id}><i style={{backgroundColor:"rgb("+labelColor(+id).slice(0,3).join(",")+")"}}/>{id} · {name}</span>)}</div></div></> : <>
    {readonly&&!team&&<button className="btn btn-primary" disabled={!!busy} onClick={()=>action("reopen",async()=>{
      const result=await api.post<{label_version_id:Version}>(versionPath+"/reopen",{request_id:requestId("reopen/"+query.label_version_id)});
      if(mounted.current)onReopen(result.label_version_id);})}>继续修改 · 派生草稿</button>}
    {!readonly&&<>
      <section className="imaging-manual-tools imaging-control-section" aria-label="手绘工具">
        <h3>手绘工具</h3><div className="imaging-tool-strip">{([["brush","画笔",BrushIcon],["eraser","橡皮",EraserIcon],["contour","闭合轮廓",LassoTool01Icon]] as const).map(([v,title,icon])=>
          <button className="btn" key={v} data-action={v} aria-pressed={direct && tool===v} disabled={blocked||stale} onClick={()=>chooseDirect(v)}><HugeiconsIcon icon={icon} size={19} aria-hidden/>{title}</button>)}</div>
        {direct && <>
          {(tool==="brush"||tool==="eraser") && <label className="field">笔刷直径 · {brushSize} px<input type="range" min={1} max={30} value={brushSize} onChange={e=>setBrushSize(+e.target.value)}/></label>}
          <div className="imaging-actions"><button className="btn btn-primary" disabled={blocked||stale||!dirty} onClick={()=>saveManual(false)}>保存本片</button>
            <button className="btn" disabled={blocked||stale||!dirty||frame.slice_index===frame.total-1} onClick={()=>saveManual(true)}>保存并下一片</button></div>
          {dirty && <p role="status" className="small">本片笔迹尚未保存。保存后可切换切片或类别。</p>}
          {previousStroke && <button className="btn" disabled={blocked} onClick={()=>{setBrush(previousStroke);cacheBrush(previousStroke);setPreviousStroke(null);}}>撤销上一笔</button>}
          {dirty && <button className="btn" disabled={blocked} onClick={()=>{const empty=new Uint8Array(frame.saved.length);cacheBrush(empty);setBrush(empty);setPreviousStroke(null);setNotice("已放弃本片笔迹。");}}>放弃本片笔迹</button>}
        </>}
      </section>
    </>}
    {canAssist&&<>
      <section id="agent-review" className="imaging-control-section imaging-assistant-section" aria-label="助手复核">
      <h3>助手复核</h3>
      {team&&<p className="small">{labels[query.label_value]} · {planes[query.plane]}第 {frame.slice_index+1} 片<br/>
        {direct?"选择纠错方式后在主切面拖框。":"在主切面拖框，松开后生成本地候选。"}</p>}
      {team?.focus&&!asking&&<button className="btn" disabled={blocked||dirty||stale} onClick={()=>{
        if(chooseReview())void localCandidates(team.focus!,"reshape");
      }}>{team.focusKind==="return"?"复核医生意见框":"复核学生疑问框"}</button>}
      {infant && <div className="infant-guide">
        <strong>婴幼儿脑 T1{preview?.age_group?" · "+preview.age_group:""} · {labels[query.label_value]}</strong>
        <p>选一种纠错方式，在图上拖框。本机结合当前轮廓、灰度和邻片找出候选，可逐处勾选预览。</p>
      </div>}
      <fieldset className="imaging-review-actions" disabled={dirty} aria-label="助手复核工具">
      <div className="imaging-actions" aria-label="纠错意图">{Object.entries(intents).map(([v,title])=>
        <button className="btn" key={v} data-action={v} disabled={blocked||stale} aria-pressed={!direct && (intent==="widen"?"add":intent==="remove_component"?"remove":intent)===v} onClick={()=>{if(!chooseReview())return;const next=v as Intent;setIntent(next);if(box)void requestModelForBox(box,next,true);}}>{title}</button>)}</div>
      {infant && <div className="infant-guide">
        {busy==="preview"?<p role="status">正在本机检查框内像素…</p>:preview?<><strong role="status">
          {preview.run_mode==="infant_vision"?"视觉复核":"本地候选"} · 已勾选 {selected.length}/{regions.length} 处</strong>
          {regions.length?<><div className="imaging-actions" aria-label="候选快速选择">{regions.map(r=>
            <button key={r.region_id} className="btn" disabled={blocked||stale} aria-pressed={selected.includes(r.region_id)}
              onClick={()=>toggleCandidate(r.region_id)}>{r.region_id} {r.action==="add"?"＋":"−"}{String(r.added_pixels||r.removed_pixels)}</button>)}</div>
            <p>绿色为补入，粉色为移除。下方可逐处定位、核对依据并确认保存。</p></>:<p>{preview.reason}</p>}
          </>:box && <button className="btn" disabled={blocked||stale} onClick={()=>requestModelForBox(box,intent)}>用当前框生成本地候选</button>}
      </div>}
      <form className="imaging-command" onSubmit={e=>{e.preventDefault();if(team)localCommand();else void askModel();}}>
        <label className="field">{infant&&!team?"给视觉模型的补充说明":"用自己的话说明意图"}<input value={instruction} maxLength={240} placeholder={team?"例如：修补边界、加宽、去多标":infant?"选填，例如只补中间缺口":"例如：这块少了一块"} disabled={blocked||stale} onChange={e=>{setInstruction(e.target.value);setConsentRequest(null);}}/></label>
        <div className="imaging-actions">
          {team&&<button className="btn" type="submit" disabled={blocked||stale||!instruction.trim()}>本地执行指令</button>}
          {canAsk?<button className="btn btn-primary" type={team?"button":"submit"} onClick={team?()=>void askModel():undefined} disabled={blocked||stale||(infant?!regions.length:!instruction.trim())}>{infant?(busy==="ask"?"正在复核候选…":"请视觉模型选区"):"发送给视觉模型 API"}</button>:<small>仅本地复核 · 管理员可在项目派单中开启视觉模型</small>}
        </div>
        {(privateCase||infant) && consentRequest && <div className="imaging-consent" role="group" aria-label="私有病例外发确认">
          <strong>允许将这次复核发送到已配置的视觉模型 API？</strong>
          <p>{infant?"将发送当前及相邻切片视图、已保存的目标轮廓、位置、类别、月龄分组、编号候选图和本次指令。模型只能选择已有候选。":"将发送当前及相邻切片的视图、标注和本次指令。"}{consentRequest.text}</p>
          <div className="imaging-actions"><button className="btn btn-primary" type="button" disabled={blocked||stale}
            onClick={()=>void askModel(consentRequest.roi,consentRequest.text,consentRequest.advice,true)}>仅本次同意并发送</button>
            <button className="btn imaging-cancel" type="button" onClick={()=>setConsentRequest(null)}>取消发送</button></div>
        </div>}
        {modelAnswer && <div aria-label="视觉模型 API 回复" role="status">
          <strong>{modelAnswer.model} · API 回复</strong><p>{modelAnswer.reply}</p>
          {infant&&<p>{preview?.recommended_ids?.length?"模型选中 "+preview.recommended_ids.join("、"):"模型未选中候选，建议保留原样。"} 最终以你的勾选为准。</p>}
          {modelAnswer.edit_plan&&<div className="imaging-plan-summary">
            <strong>{planTitles[modelAnswer.edit_plan.operation]??modelAnswer.edit_plan.operation}</strong>
            <p>{modelAnswer.edit_plan.radius_px!==null&&`${directionTitles[modelAnswer.edit_plan.direction]} · ${modelAnswer.edit_plan.radius_px} 像素 · `}范围 [{modelAnswer.edit_plan.bbox.join(", ")}]</p>
            {!!modelAnswer.edit_plan.component_ids.length&&<p>标注块：{modelAnswer.edit_plan.component_ids.join("、")}</p>}
            {!!modelAnswer.edit_plan.region_ids.length&&<p>候选：{modelAnswer.edit_plan.region_ids.join("、")}</p>}
          </div>}
          <details><summary>本次调用回执</summary><p>提问：{modelAnswer.question}</p>
            <p>随请求发送 {modelAnswer.views.length} 张视图；模型已返回图像校验码。</p>
            {modelAnswer.request_id && <p>请求编号：{modelAnswer.request_id}</p>}</details>
        </div>}
        {assistantReply && <p role="status">{assistantReply}</p>}
        {!readonly && !infant && box && !wholePreview && (intent==="remove" || intent==="remove_component") &&
          <button className="btn" type="button" disabled={blocked||stale||brush.some(Boolean)} onClick={()=>{
            chooseReview();setIntent("remove_component");void requestModelForBox(box,"remove_component",true);
          }}>预览移除框内独立标注</button>}
        {wholePreview && regions.length>0 && <div aria-label="整块移除预览">
          <p>粉色标出将移除的部分。当前预览移除 {composed.mask.reduce((n,v,i)=>n+Number(!!frame.saved[i]&&!v),0)} 个像素。</p>
          {scored?.available && <p>本片当前标签 Dice：{scored.before?.toFixed(5)} → {scored.after?.toFixed(5)}</p>}
          <div className="imaging-actions"><button className="btn btn-primary" type="button" disabled={!canSave}
            onClick={()=>save(false)}>确认并保存移除</button><button className="btn" type="button" disabled={blocked}
            onClick={()=>discard()}>取消本次移除</button></div>
        </div>}
      </form>
      </fieldset>
      </section>
    </>}
    {(!team||canAssist)&&<section className="imaging-control-section imaging-finish-section" aria-label="复核与导出">
      <h3>{team?"复核预览":"复核与导出"}</h3>
      {canAssist&&<>
      <fieldset className="imaging-review-actions" disabled={dirty} aria-label="复核操作">
      {initialBoxes.length>0 && <div className="imaging-actions">
        {initialBoxes.length>1 && <label className="field">初稿提示框<select value={boxIndex} onChange={e=>setBoxIndex(Number(e.target.value))}>
          {initialBoxes.map((b,i)=><option key={i} value={i}>{i+1} · [{b.join(", ")})</option>)}</select></label>}
        <button className="btn" disabled={blocked || stale} onClick={()=>{
          const roi=initialBoxes[boxIndex] ?? initialBoxes[0];
          if(!infant)setBox(roi);setTool("box");void requestModelForBox(roi,intent);
        }}>{infant?"复核初稿选框":"让模型复核初稿选框"}</button></div>}
      <div className="imaging-actions"><button className="btn" disabled={blocked} aria-pressed={tool==="box"} onClick={chooseReview}>框选区域</button>
        <button className="btn" disabled={blocked} aria-pressed={tool==="pan"} onClick={()=>setTool("pan")}>平移</button>
        {box && <button className="btn" disabled={blocked||stale} onClick={()=>requestModelForBox(box,intent)}>{infant||team?"重新生成本地候选":"让模型重新判断此框"}</button>}</div>
      {preview && <>
        {team&&selectable.length>0&&<div className="imaging-actions team-accept" aria-label="保存勾选区域">
          <span className="small" role="status">{changed?"已选 "+selected.length+" 处"+(brush.some(Boolean)?"，含手绘调整":"")
            :selected.length?"所选区域没有可保存的变化":"勾选下方区域后即可保存"}</span>
          <button className="btn btn-primary" disabled={!canSave} onClick={()=>save(false)}>接受并保存本片修改</button>
        </div>}
        <ImagingEvidence preview={preview} regions={regions} selected={selected} disabled={blocked||stale}
          onToggle={toggleCandidate} onFocus={id=>{setFocus(id);setComparison("step");}}/>
        {team&&regions.length>0&&!selectable.length&&<p className="small">没有可保存的区域，可换框复核或手绘调整。</p>}
        <div className="imaging-actions">{(!team||selectable.length>0||changed)&&<button className="btn" disabled={blocked||stale} onClick={()=>{setSelected([]);setFocus("");setBrush(new Uint8Array(frame.saved.length));}}>全部保持原样</button>}
          {(team?selectable.length>1:regions.some(r=>r.status==="needs_review")) && <button className="btn" disabled={blocked||stale}
            onClick={()=>setSelected(selectable.map(r=>r.region_id))}>预览全部可修改区域</button>}
          {!readonly&&(["brush","eraser"] as const).map(v=><button className="btn" key={v} data-action={v} aria-pressed={tool===v} disabled={blocked||stale}
            onClick={()=>{setTool(v);setComparison("step");setShowMask(true);}}>{v==="brush"?"画笔补入":"画笔擦除"}</button>)}</div>
        {!readonly && (tool==="brush" || tool==="eraser") && <label className="field">笔刷直径 · {brushSize} px<input type="range" min={1} max={30} value={brushSize} onChange={e=>setBrushSize(+e.target.value)}/></label>}
        {!team&&<SelectionScore score={scored} error={evaluation.key===selectionKey?evaluation.error ?? "":""} loading={!!selection}/>}
        {evaluation.key===selectionKey && evaluation.error && !stale && <button className="btn" onClick={()=>setScoreRetry(v=>v+1)}>重新评分</button>}
        <div className="imaging-actions">{!readonly&&(!team||changed||selectable.length>0)&&<>
          {!team&&<button className="btn btn-primary" disabled={!canSave} onClick={()=>save(false)}>接受并保存本片修改</button>}
          {team&&!selectable.length&&<button className="btn btn-primary" disabled={!canSave} onClick={()=>save(false)}>保存手绘修改</button>}
          <button className="btn" disabled={!canSave||frame.slice_index>=frame.total-1} onClick={()=>save(true)}>保存并继续下一片</button></>}
          <button className="btn" disabled={blocked} onClick={()=>{discard();setNotice("已丢弃本次预览，原框已保留。");}}>丢弃预览</button></div></>}
      {sourceMatches && <div className="imaging-actions"><button className="btn" disabled={blocked||frame.slice_index===0} onClick={()=>propagate(-1)}>{infant||team?"本地复核前一片":"让模型复核前一片"}</button>
        <button className="btn" disabled={blocked||frame.slice_index===frame.total-1} onClick={()=>propagate(1)}>{infant||team?"本地复核后一片":"让模型复核后一片"}</button></div>}
      </fieldset>
      {!team&&<button className="btn" disabled={blocked||changed} onClick={()=>action("finish",async()=>{
        await api.post(versionPath+"/finish",{expected_revision:frame.revision});if(mounted.current)onRefresh();
      })}>{ours?"仅完成标注，不微调":"完成这次标注"}</button>}</>}
    {!team&&<button className="btn" disabled={!!busy || dirty} onClick={()=>action("export",async()=>{
      const response=await workspaceFetch(versionPath+"/export",{headers:{"X-Demo-Role":getRole()}});
      if(!response.ok){const data=await response.json().catch(()=>({}));throw new Error(data.detail || "下载失败 ("+response.status+")");}
      const blob=await response.blob();
      const url=URL.createObjectURL(blob);
      const link=document.createElement("a");link.href=url;link.download=query.case_id+"-v"+query.label_version_id+".zip";
      document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
    })}>下载标注包（NIfTI）</button>}
    </section>}
    {busy && <p role="status">{busy==="preview"?"正在检查框内像素与知识证据…":"正在提交…"}</p>}
    {notice && <p className="small" role="status">{notice}</p>}
    {error && <p role="alert" className="guide-error">{error}</p>}
    {stale && team && <button className="btn" disabled={!!busy} onClick={onRefresh}>重新读取工作单</button>}
    {stale && !team && <button className="btn" onClick={()=>{
      if(direct && dirty)rebaseBrush.current={edits:brush.slice(),oldKey:brushKey};
      else discard();
      onRefresh();
    }}>{direct && dirty?"在最新修订上重新预览笔迹":"刷新当前修订并保留框"}</button>}
  </>}
    {team?.controls}
    {ours && <OursLearning key={versionPath+"-"+frame.revision} path={versionPath+"/learning"}
      revision={frame.revision} completed={readonly} onOpen={onOpen} onRefresh={onRefresh} action={action}
      disabled={!!busy || pending || switchingContext || stale} unsaved={pendingEdit || dirty || changed}/>}
  </aside></div>;
}

function remembered(key:string,task:ImagingTask,run:ImagingRun):SliceKey {
  let saved:Partial<SliceKey>={};
  try{saved=JSON.parse(localStorage.getItem(key) ?? "{}") ?? {};}catch{/* No stored position. */}
  const label=Number(saved.label_value ?? run.resume_class);
  return {plane:saved.plane && planes[saved.plane]?saved.plane:run.resume_plane ?? run.plane ?? task.plane ?? "axial",
    label_value:label>0&&task.labels[label]?label:Number(Object.keys(task.labels).find(v=>Number(v)>0)),
    slice_index:saved.slice_index ?? run.resume_slice};
}
function locationKey(where:SliceKey) {
  return [where.plane,where.label_value,where.slice_index ?? "center"].join("/");
}

export default function ImagingEditor({task,run,onOpen}:{task:ImagingTask;run:ImagingRun;onOpen:OpenVersion}) {
  const storageKey="zsyy.imaging.position/"+run.task_id+"/"+run.case_id+"/"+run.label_version_id;
  const [params,setParams]=useSearchParams();
  const [resume,setResume]=useState<SliceKey>(()=>remembered(storageKey,task,run));
  const plane=params.get("plane"), label=Number(params.get("label")),slice=Number(params.get("slice"));
  const hasPlane=!!plane && Object.prototype.hasOwnProperty.call(planes,plane);
  const hasLabel=Number.isSafeInteger(label) && label>0 && Object.prototype.hasOwnProperty.call(task.labels,label);
  const hasSlice=Number.isSafeInteger(slice) && slice>0;
  const hasPosition=hasPlane || hasLabel || hasSlice;
  const location:SliceKey=hasPosition ? {
    plane:hasPlane?plane:resume.plane,label_value:hasLabel?label:resume.label_value,
    slice_index:hasSlice?slice-1:hasPlane?undefined:resume.slice_index,
  }:resume;
  const [findLast,setFindLast]=useState(()=>!hasPosition && !localStorage.getItem(storageKey) && run.resume_slice==null);
  const [reload,setReload]=useState(0);
  const [allLabels,setAllLabels]=useState(false);
  const [indices,setIndices]=useState<PlaneIndices>({});
  const browse=(plane:VolumePlane,i:number)=>setIndices(prev=>prev[plane]===i ? prev : {...prev,[plane]:i});
  const query={case_id:run.case_id,task_id:run.task_id,label_version_id:run.label_version_id,...location};
  const result=useFrame(findLast && !hasPosition?null:{...query,include_labels:true},reload,indices);
  const shown=result.shown;
  const frame=shown?.frame;
  const displayed=shown?.query ?? query;
  const where=locationKey(displayed);
  const [locked,setLocked]=useState(false);
  const manualVersion=run.method_id==="manual_drawing";
  const [direct,setDirect]=useState(manualVersion);
  const [dirty,setDirty]=useState(false);
  const [source,setSource]=useState<SavedSource|null>(null);
  const [neighbor,setNeighbor]=useState<{where:string;proposal:Neighbor}|null>(null);
  const [history,setHistory]=useState<HistoryItem[]>([]);
  const [historyError,setHistoryError]=useState("");
  useEffect(()=>{
    if(!result.frame)return;
    const viewed={...location,slice_index:result.frame.slice_index};
    localStorage.setItem(storageKey,JSON.stringify(viewed));
    // The URL controls explicit views; preserve a fallback for links that omit the position.
    if(hasPosition)setResume(prior=>locationKey(prior)===locationKey(viewed)?prior:viewed);
  },[result.frame,where,storageKey]);
  useEffect(()=>{
    const abort=new AbortController();
    api.get<{history:HistoryItem[]}>(base+"/imaging/versions/"+encodeURIComponent(run.label_version_id)+"/history",abort.signal)
      .then(v=>{
        setHistory(v.history);setHistoryError("");
        if(findLast){
          const last=[...v.history].sort((a,b)=>b.revision-a.revision).find(row=>row.slice_index!=null && row.slice_index>=0 && row.label_value>0 && task.labels[row.label_value] && planes[row.plane]);
          if(last)setResume({plane:last.plane,label_value:last.label_value,slice_index:last.slice_index});
          setFindLast(false);
        }
      }).catch(e=>{if(!abort.signal.aborted){setHistoryError(message(e));setFindLast(false);}});
    return ()=>abort.abort();
  },[run.label_version_id,reload]);
  function navigate(next:SliceKey,nextNeighbor?:Neighbor) {
    setNeighbor(nextNeighbor?{where:locationKey(next),proposal:nextNeighbor}:null);
    const search=new URLSearchParams(params);
    search.set("plane",next.plane);search.set("label",String(next.label_value));
    if(next.slice_index==null)search.delete("slice");else search.set("slice",String(next.slice_index+1));
    setParams(search,{replace:true});
  }
  const lastEdit=history.find(r=>r.propagatable && r.plane===displayed.plane &&
    r.slice_index===frame?.slice_index && r.label_value===displayed.label_value);
  const restoredSource:SavedSource|null=lastEdit?.edit_id && lastEdit?.box && lastEdit.intent ?
    {id:lastEdit.edit_id,box:lastEdit.box,intent:lastEdit.edit_goal ?? lastEdit.intent,index:lastEdit.slice_index,
      plane:lastEdit.plane,label:lastEdit.label_value}:null;
  return <div className="guided-editor imaging-page"><header className="editor-heading"><div><span className="eyebrow">{task.modality} · {task.name}</span>
    <h1>{run.case_id}</h1><p>{manualVersion?"初稿来源":"初稿方法"} · {methodTitle(run.method_id)}{run.metadata?.generation && " · 微调第 "+run.metadata.generation+" 轮"} · 标注版本 #{run.label_version_id}</p></div><Link className="btn" to="/annotation?tab=records">返回我的标注</Link></header>
    <EditorSelectors location={location} indices={indices} locked={locked||dirty} allLabels={allLabels}
      labels={task.labels} nativeFrames={shown?.planes} navigate={navigate}
      setAllLabels={all=>{setAllLabels(all);if(all)setNeighbor(null);}}/>
    {result.error && <div className="guide-error" role="alert">{result.error} <button className="btn" onClick={()=>setReload(v=>v+1)}>重新读取</button></div>}
    {frame && shown?.planes ? <fieldset className="imaging-frame-state" aria-busy={!result.frame}><EditSlice query={displayed} frame={frame} onNavigate={navigate}
      ours={run.method_id==="ours_medsam2_bijros"} onOpen={onOpen}
      pending={!result.frame} switchingContext={location.plane!==displayed.plane || location.label_value!==displayed.label_value}
      requestedIndex={location.plane===displayed.plane ? location.slice_index : undefined}
      allLabels={allLabels} labels={task.labels}
      indices={indices} onBrowse={browse} nativeFrames={shown.planes} privateCase={!!frame.private_case || !!task.private}
      history={history} historyError={historyError} neighbor={neighbor?.where===where?neighbor.proposal:null} lastSource={restoredSource ?? source} onLock={setLocked}
      direct={direct} onDirect={setDirect} onDirty={setDirty}
      onSaved={(saved,next)=>{setSource(saved);setNeighbor(null);setReload(v=>v+1);if(next)navigate({...location,slice_index:frame.slice_index+1});}}
      onRefresh={()=>{setSource(null);setHistory([]);setReload(v=>v+1);}} onReopen={id=>onOpen({...run,label_version_id:id},{...location,slice_index:frame.slice_index})}/></fieldset>
      : !result.error && <p role="status">正在读取切片和轮廓…</p>}
    {!manualVersion && run.metadata && <details className="panel imaging-history"><summary>查看初稿推理记录</summary>
      <p>方法 {methodTitle(run.method_id)} · {({fresh:"本次新推理",cached:"缓存结果",simulated:"模拟结果"} as Record<string,string>)[run.metadata.run_mode ?? ""] ?? run.metadata.run_mode ?? "来源未登记"}
        {typeof run.metadata.elapsed_seconds==="number" && " · "+run.metadata.elapsed_seconds.toFixed(3)+" 秒"}</p>
      {run.metadata.age_group && <p>月龄 {run.metadata.age_months} 个月 · 使用权重 {run.metadata.age_group}</p>}
      {run.metadata.training_overlap && <p>{({reference_seen:"本例在模型训练的有标签参考清单中。",unlabelled_seen:"本例在模型训练的无标签清单中。"} as Record<string,string>)[run.metadata.training_overlap] ?? "本例与模型训练清单的关联待核对。"}</p>}
      {run.metadata.geometry && <p>原生体积 {(run.metadata.geometry.orig_shape ?? run.metadata.geometry.shape)?.join(" × ")}，
        标准方向体素间距 {run.metadata.geometry.spacing_mm?.map(v=>Number(v.toFixed(3))).join(" × ")} mm</p>}
      {run.metadata.checkpoint_sha256 && <p className="small">基座 SHA-256 · {run.metadata.checkpoint_sha256}</p>}
      {run.metadata.head_sha256 && <p className="small">第 {run.metadata.generation} 轮微调输出层 SHA-256 · {run.metadata.head_sha256}</p>}
    </details>}
  </div>;
}

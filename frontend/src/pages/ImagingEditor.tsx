import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { HugeiconsIcon } from "@hugeicons/react";
import { BrushIcon, EraserIcon, LassoTool01Icon } from "@hugeicons/core-free-icons";
import { api, ApiError, getRole, newRequestId } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import { base, compose, decodeRegion, describe, draftBoxes, intents, message, methodTitle, patch, planes, priorComparison, type Box, type DecodedRegion,
  type FrameQuery, type HistoryItem, type ImagingRun, type ImagingTask, type Intent, type LoadedFrame, type Preview,
  type Score, type SliceKey, type Version } from "../lib/imaging";
import { ImagingFrame, useFrame } from "../components/ImagingFrame";
import { ImagingEvidence, SelectionScore } from "../components/ImagingEvidence";
import type { Overlay, Tool } from "../components/SliceViewer";
import { reviewCommand, widenFeedback, type ReviewAction } from "../lib/reviewCommand";
import type { OpenVersion } from "./ImagingStart";

interface Neighbor {source:string;box:Box;intent:ReviewAction}
interface ModelAnswer {reply:string;action:ReviewAction|"none";model:string;request_id:string|null;base_revision:number;views:string[]}
interface SavedSource {id:string;box:Box;intent:ReviewAction;index:number;plane:string;label:number}
const rules={1:[72,220,164,150],2:[228,92,154,150],3:[255,165,55,175],4:[176,129,255,170]} as Overlay["palette"];
const outlines=[{value:1,color:"#7dffd2"},{value:2,color:"#ff9ac6"},{value:3,color:"#ffb73d"},{value:4,color:"#c9a7ff"}];

interface EditProps {
  frame:LoadedFrame; query:FrameQuery; neighbor:Neighbor|null; lastSource:SavedSource|null;
  onNavigate:(next:SliceKey,neighbor?:Neighbor)=>void; onSaved:(source:SavedSource|null,next:boolean)=>void;
  onRefresh:()=>void; history:HistoryItem[]; historyError:string; onReopen:(version:Version)=>void; onLock:(locked:boolean)=>void;
  manualVersion:boolean; direct:boolean; onDirect:(value:boolean)=>void; onDirty:(value:boolean)=>void;
}
function EditSlice({frame,query,neighbor,lastSource,onNavigate,onSaved,onRefresh,history,historyError,onReopen,onLock,manualVersion,direct,onDirect,onDirty}:EditProps) {
  const [box,setBox]=useState<Box|null>(neighbor?.box ?? frame.last_review_box ?? null);
  const initialBoxes=useMemo(()=>draftBoxes(frame,query),[frame,query.label_value]);
  const scope=typeof frame.coverage==="object" && frame.coverage && "scope" in frame.coverage ? frame.coverage.scope : null;
  const coverageText=manualVersion?"从空白建立":scope==="volume"?"整卷推理":scope==="roi" ?
    (initialBoxes.length?`本片本类有 ${initialBoxes.length} 个初稿选框`:"本片本类尚无初稿覆盖"):"";
  const [boxIndex,setBoxIndex]=useState(0);
  const [intent,setIntent]=useState<ReviewAction>(neighbor?.intent ?? "add");
  const [mode,setMode]=useState<"local"|"vision">("local");
  const [instruction,setInstruction]=useState("");
  const [assistantReply,setAssistantReply]=useState("");
  const [modelAnswer,setModelAnswer]=useState<(ModelAnswer & {question:string})|null>(null);
  const [replyRegion,setReplyRegion]=useState("");
  const [consent,setConsent]=useState(false);
  const [tool,setTool]=useState<Tool>(direct?"brush":"box");
  const [brushSize,setBrushSize]=useState(5);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [regions,setRegions]=useState<DecodedRegion[]>([]);
  const [selected,setSelected]=useState<string[]>([]);
  const [focus,setFocus]=useState("");
  const [brush,setBrush]=useState(()=>new Uint8Array(frame.saved.length));
  const [previousStroke,setPreviousStroke]=useState<Uint8Array|null>(null);
  const rebaseBrush=useRef<{edits:Uint8Array;oldKey:string}|null>(null);
  const brushKey=["zsyy.manual-pending",query.label_version_id,query.plane,frame.slice_index,query.label_value,frame.revision].join("/");
  const dirty=direct && brush.some(Boolean);
  const [comparison,setComparison]=useState("step");
  const [showMask,setShowMask]=useState(true);
  const [busy,setBusy]=useState("");
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [stale,setStale]=useState(false);
  const [scoreRetry,setScoreRetry]=useState(0);
  const [evaluation,setEvaluation]=useState<{key:string;score?:Score;error?:string}>({key:""});
  const mounted=useRef(true);
  const generation=useRef(0);
  const mutation=useRef(false);
  const retry=useRef<{key:string;id:string}|null>(null);
  const [restore,setRestore]=useState("");
  const versionPath=base+"/imaging/versions/"+encodeURIComponent(query.label_version_id!);
  const readonly=!!frame.completed;
  useEffect(()=>{onDirty(dirty);return ()=>onDirty(false);},[dirty,onDirty]);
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
  const scratch=useMemo(()=>composed.mask.slice(),[composed]);
  const prior=useMemo(()=>priorComparison(preview,frame),[preview,frame]);
  const overlay=useMemo(()=>{
    if(comparison==="prior" && prior)return [{labels:prior.changed,palette:rules,contour:outlines}];
    const original=comparison==="initial" && frame.initial ? frame.initial : frame.saved;
    const result=comparison==="initial" ? frame.saved : composed.mask;
    const labels=new Uint8Array(original.length);
    for(let i=0;i<labels.length;i++) {
      if(comparison==="step" && composed.conflicts[i]) labels[i]=3;
      else if(result[i]!==original[i]) labels[i]=result[i]?1:2;
    }
    return [{labels,palette:rules,contour:outlines}];
  },[comparison,frame,composed,prior]);
  const selection=useMemo(()=>preview ? {preview_id:preview.preview_id,expected_revision:preview.base_revision,
    accepted_region_ids:selected,manual_add:patch(brush,frame.width,1),manual_remove:patch(brush,frame.width,2)} : null,[preview,selected,brush,frame.width]);
  const selectionKey=JSON.stringify(selection);
  const scored=evaluation.key===selectionKey?evaluation.score ?? null:null;
  useEffect(()=>{
    if(!selection || stale)return;
    let current=true;
    const timer=setTimeout(()=>{
      api.post<Score>(base+"/corrections/score",selection).then(score=>{if(current)setEvaluation({key:selectionKey,score});})
        .catch(e=>{if(current){setEvaluation({key:selectionKey,error:message(e)});if(e instanceof ApiError && [409,410].includes(e.status))setStale(true);}});
    },120);
    return ()=>{current=false;clearTimeout(timer);};
  },[selectionKey,scoreRetry,stale]);
  function discard(nextTool:Tool=direct?"brush":"box") {
    setModelAnswer(null);
    setAssistantReply("");setReplyRegion("");
    generation.current++;setBusy("");setPreview(null);setRegions([]);setSelected([]);setFocus("");setComparison("step");setBrush(new Uint8Array(frame.saved.length));
    setEvaluation({key:""});setStale(false);setTool(nextTool);setRestore("");setPreviousStroke(null);
  }
  // A navigation or a new box invalidates all outstanding preview and score results.
  async function propose(roi:Box,action:ReviewAction,source?:string,reviewMode=mode,fromModel=false) {
    if(dirty){setNotice("本片还有未保存的笔迹。请先保存本片或放弃笔迹，再进行复核。");return;}
    if(!fromModel)setModelAnswer(null);
    onDirect(false);setTool("box");
    const whole=action==="remove_component";
    if(whole)reviewMode="local";
    const approved=reviewMode==="vision" && consent;
    if(reviewMode==="vision" && !approved){setAssistantReply("请先勾选本次视觉复核的发送同意，再用原框预览。");setReplyRegion("");return;}
    if(approved)setConsent(false);
    const id=++generation.current;
    setAssistantReply("正在检查当前框…");setReplyRegion("");
    setError("");setNotice("");setBusy("preview");setPreview(null);setSelected([]);setRegions([]);setFocus("");
    setBrush(new Uint8Array(frame.saved.length));setEvaluation({key:""});setComparison("step");setStale(false);
    try {
      const response=await api.post<Preview>(base+"/corrections/preview",{...query,slice_index:frame.slice_index,
        expected_revision:frame.revision,box:roi,intent:action==="widen"?"add":whole?"remove":action,mode:reviewMode,consent_external:approved,
        ...(action==="widen"||whole?{edit_goal:action}:{}),
        ...(source && !whole ? {source_edit_id:source}: {})});
      if(!mounted.current || generation.current!==id)return;
      if(response.base_revision!==frame.revision)throw new Error("预览对应的修订已变化，请刷新当前修订。");
      const candidates=response.regions.map(r=>decodeRegion(r,frame.width,frame.height));
      setPreview(response);setRegions(candidates);
      const defaults=candidates.filter(r=>r.status==="suggested" && (r.add.some(Boolean)||r.remove.some(Boolean)));
      setSelected(action==="widen"?[]:defaults.map(r=>r.region_id));
      const target="第 "+(frame.slice_index+1)+" 片 · "+(frame.slice_context?.target_name ?? "标签 "+query.label_value);
      if(whole){
        setShowMask(true);
        if(candidates.length===1){
          const island=candidates[0];
          setSelected([island.region_id]);setFocus(island.region_id);
        }
        setAssistantReply(response.reason ?? "请核对框内标注。");
      }else if(action==="widen"){
        const feedback=widenFeedback(response,candidates,roi,frame.spacing ?? [1,1],target);
        setAssistantReply(feedback.text);setReplyRegion(feedback.id);setFocus(feedback.id);
      }else{
        const editCount=candidates.filter(r=>r.add.some(Boolean)||r.remove.some(Boolean)).length;
        setAssistantReply(target+"："+(editCount?"有 "+editCount+" 处可修改候选，默认选中 "+defaults.length+" 处。可在下方逐处定位和预览。"
          :response.reason ?? "当前框没有可修改的候选。"));
      }
      setNotice(response.degraded_reason || response.run_mode.includes("fallback")?"视觉复核已降级，请查看实际工具回执。":"预览已生成，可以逐区选择或用画笔调整。");
    } catch(e) {if(mounted.current && generation.current===id) {setAssistantReply("本次复核未完成，当前框已保留。");setError(message(e));if(e instanceof ApiError && e.status===409)setStale(true);}}
    finally {if(mounted.current && generation.current===id)setBusy("");}
  }
  useEffect(()=>{
    discard();setError("");
    if(readonly)return;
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
  },[frame]);
  useEffect(()=>{
    const timer=setTimeout(()=>{if(neighbor && !readonly)void propose(neighbor.box,neighbor.intent,neighbor.source);},0);
    return ()=>clearTimeout(timer);
  },[]);
  function strokeEnd(changed:boolean) {
    if(!changed)return;
    if(!direct && !box)return;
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
    onDirect(false);setTool("box");setComparison("step");return true;
  }
  async function askModel(){
    if(dirty||busy||stale||!consent||!instruction.trim())return;
    const id=++generation.current;
    const question=instruction;
    setConsent(false);setBusy("ask");setModelAnswer(null);setAssistantReply("");setReplyRegion("");setError("");setNotice("");
    try{
      const answer=await api.post<ModelAnswer>(base+"/corrections/ask",{...query,slice_index:frame.slice_index,
        expected_revision:frame.revision,box,preview_id:preview?.preview_id,message:question,consent_external:true});
      if(!mounted.current||id!==generation.current)return;
      if(answer.base_revision!==frame.revision)throw new Error("回复对应的标注修订已变化，请刷新后再问。");
      setModelAnswer({...answer,question});
      if(answer.action==="none")return;
      const requested=answer.action==="remove" && reviewCommand(question)==="remove_component"?"remove_component":answer.action;
      if(brush.some(Boolean)){
        setAssistantReply("已有未保存的笔迹，当前预览已保留。请先处理笔迹，再执行模型建议。");return;
      }
      chooseReview();setIntent(requested);setMode("local");
      if(box)await propose(box,requested,neighbor?.source,"local",true);
      else setAssistantReply("请框出你指的位置，松手后会按模型建议生成本地预览。");
    }catch(e){
      if(mounted.current&&id===generation.current){
        setAssistantReply("模型 API 调用未完成。"+message(e));
        if(e instanceof ApiError && (e.status===409||e.status===410))setStale(true);
      }
    }finally{if(mounted.current&&id===generation.current)setBusy("");}
  }
  function interpret() {
    if(dirty)return;
    setModelAnswer(null);
    const command=reviewCommand(instruction);
    setReplyRegion("");
    if(command==="clarify"){setAssistantReply("这句话没有执行新的复核。请确认想做的一项操作，例如“框内连接处加粗”“去掉多画的部分”或“解释当前区域”。");return;}
    if(command==="explain"){
      const region=regions.find(r=>r.region_id===focus) ?? regions[0];
      if(!region){setAssistantReply("当前还没有可解释的候选。先圈出需要复核的区域。");return;}
      setFocus(region.region_id);
      setAssistantReply("区域 "+(regions.indexOf(region)+1)+" · "+region.reason+" "+describe(region.vision_review ?? ""));
      return;
    }
    if(command==="keep"){
      setSelected([]);setBrush(new Uint8Array(frame.saved.length));
      setAssistantReply("当前区域选择和画笔修改已清空，切片保留原样。");return;
    }
    chooseReview();setIntent(command);
    const title=command==="widen"?"加宽当前轮廓":command==="remove_component"?"预览整块移除":intents[command];
    setAssistantReply(box?"已选择"+title+"，将复用当前框。":"已选择"+title+"。请在图上框住疑问区域，让要检查的位置靠近框中心。");
    if(box)void propose(box,command,neighbor?.source);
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
  const changed=composed.mask.some((value,i)=>value!==frame.saved[i]);
  function saveManual(next:boolean){
    if(!direct || !dirty || stale || readonly)return;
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
    if(!selection || !scored || !box)return;
    void action("save",async()=>{
      const body={...selection,...(scored.mask_digest?{mask_digest:scored.mask_digest}:{})};
      const result=await api.post<{edit_id?:string;revision:number;mask_digest?:string}>(base+"/corrections/accept",{...body,request_id:requestId(JSON.stringify(body))});
      if(!mounted.current)return;
      const id=result.edit_id;
      onSaved(id?{id,box,intent,index:frame.slice_index,plane:query.plane,label:query.label_value}:null,next);
      if(result.mask_digest && scored.mask_digest && result.mask_digest!==scored.mask_digest) throw new Error("保存回执与评分摘要不一致，请核查修订历史。");
      setNotice("切片修改已保存。");
    });
  }
  function propagate(delta:number) {
    if(!lastSource)return;
    onNavigate({...query,slice_index:frame.slice_index+delta},{source:lastSource.id,box:lastSource.box,intent:lastSource.intent==="remove_component"?"remove":lastSource.intent});
  }
  const sourceMatches=lastSource && lastSource.index===frame.slice_index && lastSource.label===query.label_value && lastSource.plane===query.plane;
  const blocked=!!busy || readonly;
  const needsSendConsent=!!instruction.trim() && !consent && !blocked && !stale && !dirty;
  const canSave=!blocked && !stale && !!scored && changed;
  const wholePreview=preview?.slice_context?.roi.edit_goal==="remove_component";
  return <div className="imaging-edit-grid"><nav className="imaging-jump" aria-label="编辑器区段"><a href="#annotation-image">查看影像</a><a href="#annotation-tools">标注工具</a></nav><div id="annotation-image" tabIndex={-1}>
    <ImagingFrame frame={frame} query={query} onSlice={i=>onNavigate({...query,slice_index:i})} navLocked={mutation.current||dirty}
      tool={comparison==="step"?tool:"pan"} box={box} focus={regions.find(r=>r.region_id===focus)?.bbox}
      disabled={blocked || stale || (tool==="box" && mode==="vision" && !consent)} brushSize={brushSize}
      mask={comparison==="initial"?frame.saved:scratch} showMask={showMask} overlays={overlay}
      onBox={b=>{setBox(b);void propose(b,intent);}} onStrokeEnd={strokeEnd} onStrokeCancel={()=>scratch.set(composed.mask)}>
      <div className="imaging-legend"><span className="legend-current">◯ 当前类别 · {query.label_value}</span><span>＋ 新增</span><span>− 删除</span><span>◇ 保护冲突</span>{comparison==="prior" && <span>◇ 先验差异 {prior?.count} 像素</span>}</div>
    </ImagingFrame>
    <div className="panel imaging-comparison"><label className="field">差异基准<select value={comparison} onChange={e=>setComparison(e.target.value)}>
      <option value="step">已保存 → 当前预览</option><option value="initial" disabled={!frame.initial}>初稿 → 当前保存版</option><option value="prior" disabled={!prior}>开启与关闭先验的差异位置</option></select></label>
      <label><input type="checkbox" checked={showMask} onChange={e=>setShowMask(e.target.checked)}/> 高亮当前类别</label></div>
    <details className="panel imaging-history"><summary>修订历史与回退 · 当前 r{frame.revision}</summary>
      {historyError && <p role="alert">{historyError}</p>}
      <p>恢复所选版本会新增一条修订。</p><label className="field">历史修订<select value={restore} onChange={e=>setRestore(e.target.value)}><option value="">选择要恢复的修订</option>
        {[...new Set([0,...history.map(row=>row.revision)])].filter(v=>v<frame.revision).sort((a,b)=>b-a).map(rev=>{
          const row=history.find(h=>h.revision===rev);
          return <option key={rev} value={rev}>r{rev}{row?.slice_index!=null && row.slice_index>=0?" · 第 "+(row.slice_index+1)+" 片 · 标签 "+row.label_value:" · 初稿"}</option>;})}</select></label>
      <button className="btn" disabled={blocked || dirty || restore===""} onClick={()=>action("restore",async()=>{
        await api.post(versionPath+"/restore",{expected_revision:frame.revision,revision:Number(restore),request_id:requestId("restore/"+frame.revision+"/"+restore)});
        if(mounted.current)onSaved(null,false);
      })}>回退到所选修订</button></details>
  </div><aside className="editor-tools imaging-controls" id="annotation-tools" tabIndex={-1}>
    <h2>{readonly?"已完成的标注":direct?"手动勾画":"单框纠错"}</h2>
    <p className="small">修订 r{frame.revision} · {frame.width} × {frame.height} 像素{coverageText && " · "+coverageText}</p>
    {readonly?<button className="btn btn-primary" disabled={!!busy} onClick={()=>action("reopen",async()=>{
      const result=await api.post<{label_version_id:Version}>(versionPath+"/reopen",{request_id:requestId("reopen/"+query.label_version_id)});
      if(mounted.current)onReopen(result.label_version_id);})}>继续修改 · 派生草稿</button>:<>
      <section className="imaging-manual-tools" aria-label="手绘工具">
        <h3>手绘工具</h3><div className="imaging-tool-strip">{([["brush","画笔",BrushIcon],["eraser","橡皮",EraserIcon],["contour","闭合轮廓",LassoTool01Icon]] as const).map(([v,title,icon])=>
          <button className="btn" key={v} aria-pressed={direct && tool===v} disabled={blocked||stale} onClick={()=>chooseDirect(v)}><HugeiconsIcon icon={icon} size={19} aria-hidden/>{title}</button>)}</div>
        {direct && <>
          <p className="small">{tool==="contour"?"沿器官边缘拖动，松手后闭合并填充。":tool==="eraser"?"拖动擦除当前类别的轮廓。":"在影像上拖动画笔，勾画当前类别。"}</p>
          {(tool==="brush"||tool==="eraser") && <label className="field">笔刷直径 · {brushSize} px<input type="range" min={1} max={30} value={brushSize} onChange={e=>setBrushSize(+e.target.value)}/></label>}
          <div className="imaging-actions"><button className="btn btn-primary" disabled={blocked||stale||!dirty} onClick={()=>saveManual(false)}>保存本片</button>
            <button className="btn" disabled={blocked||stale||!dirty||frame.slice_index===frame.total-1} onClick={()=>saveManual(true)}>保存并下一片</button></div>
          {dirty && <p role="status" className="small">本片笔迹尚未保存。保存后可切换切片或类别。</p>}
          {previousStroke && <button className="btn" disabled={blocked} onClick={()=>{setBrush(previousStroke);cacheBrush(previousStroke);setPreviousStroke(null);}}>撤销上一笔</button>}
          {dirty && <button className="btn" disabled={blocked} onClick={()=>{const empty=new Uint8Array(frame.saved.length);cacheBrush(empty);setBrush(empty);setPreviousStroke(null);setNotice("已放弃本片笔迹。");}}>放弃本片笔迹</button>}
        </>}
      </section>
      <div className="imaging-assistant-head"><h3>助手复核</h3><span className="small" role="status" aria-label="助手状态">{busy==="ask"?"正在询问视觉模型":busy==="preview"?"正在复核":preview?"已执行 · "+(preview.run_mode==="local"?"本地复核":preview.run_mode):modelAnswer?"模型已回复":"待命"}</span></div>
      {frame.slice_context && <p className="small" aria-label="本次复核目标">
        {frame.slice_context.task_name} · {planes[frame.plane]}第 {frame.slice_context.slice_number}/{frame.total} 片<br/>
        当前目标：标签 {frame.slice_context.label_value} · {frame.slice_context.target_name ?? "结构名称待核实"}
        {frame.slice_context.name_source==="local_training_dictionary" && "（本地训练字典）"}
      </p>}
      <fieldset className="imaging-review-actions" disabled={dirty} aria-label="助手复核工具">
      <div className="imaging-actions" aria-label="纠错意图">{Object.entries(intents).map(([v,title])=>
        <button className="btn" key={v} disabled={blocked} aria-pressed={!direct && (intent==="widen"?"add":intent==="remove_component"?"remove":intent)===v} onClick={()=>{chooseReview();const next=v as Intent;setIntent(next);if(box && (mode==="local"||consent))void propose(box,next);}}>{title}</button>)}</div>
      <form className="imaging-command" onSubmit={e=>{e.preventDefault();void askModel();}}>
        <label className="field">用自己的话说明意图<input value={instruction} maxLength={240} placeholder="例如：这块少了一块" disabled={blocked||stale} onChange={e=>setInstruction(e.target.value)}/></label>
        <label className="imaging-send-consent">
          <input type="checkbox" disabled={blocked} checked={consent} onChange={e=>setConsent(e.target.checked)}/>
          <span><strong>允许本次发送给视觉模型</strong>
            <small>发送当前整张切片、已保存轮廓、目标类别、框内和邻片视图。提问时也会发送你输入的原话。</small></span>
        </label>
        {needsSendConsent &&
          <p className="imaging-consent-hint" id="visual-send-hint">请先勾选上方授权，再发送给视觉模型。</p>}
        <div className="imaging-actions"><button className="btn btn-primary" type="submit" aria-describedby={needsSendConsent ? "visual-send-hint" : undefined} disabled={blocked||stale||!consent||!instruction.trim()}>发送给视觉模型 API</button>
          <button className="btn" type="button" disabled={blocked||stale||!instruction.trim()} onClick={interpret}>本地解析意图</button></div>
        {modelAnswer && <div aria-label="视觉模型 API 回复" role="status">
          <strong>{modelAnswer.model} · API 回复</strong><p>{modelAnswer.reply}</p>
          <details><summary>本次调用回执</summary><p>提问：{modelAnswer.question}</p>
            <p>随请求发送 {modelAnswer.views.length} 张视图；模型已返回图像校验码。</p>
            {modelAnswer.request_id && <p>请求编号：{modelAnswer.request_id}</p>}</details>
        </div>}
        {assistantReply && <p role="status">{assistantReply}</p>}
        {box && !wholePreview && (intent==="remove" || intent==="remove_component" || reviewCommand(instruction)==="remove_component") &&
          <button className="btn" type="button" disabled={blocked||stale||brush.some(Boolean)} onClick={()=>{
            chooseReview();setIntent("remove_component");void propose(box,"remove_component",undefined,"local");
          }}>预览移除框内独立标注</button>}
        {wholePreview && regions.length>0 && <div aria-label="整块移除预览">
          <p>粉色标出将移除的部分。当前预览移除 {composed.mask.reduce((n,v,i)=>n+Number(!!frame.saved[i]&&!v),0)} 个像素。</p>
          {scored?.available && <p>本片当前标签 Dice：{scored.before?.toFixed(5)} → {scored.after?.toFixed(5)}</p>}
          <div className="imaging-actions"><button className="btn btn-primary" type="button" disabled={!canSave}
            onClick={()=>save(false)}>确认并保存移除</button><button className="btn" type="button" disabled={blocked}
            onClick={()=>discard()}>取消本次移除</button></div>
        </div>}
        {replyRegion && preview && <button className="btn" type="button" disabled={blocked||stale} onClick={()=>{
          if(brush.some(Boolean) && !window.confirm("只预览这一处会清除本次未保存的画笔微调。继续吗？"))return;
          setBrush(new Uint8Array(frame.saved.length));setSelected([replyRegion]);setFocus(replyRegion);
          setShowMask(true);setComparison("step");}}>只预览这一处</button>}
        {replyRegion && selected.length===1 && selected[0]===replyRegion && scored?.available &&
          <p>本片当前类别 Dice：{scored.before?.toFixed(5) ?? "—"} → {scored.after?.toFixed(5) ?? "—"}（对照配对参考）。</p>}
      </form>
      <label className="field">复核方式<select aria-label="复核方式" disabled={blocked} value={mode} onChange={e=>{discard();setMode(e.target.value as typeof mode);setConsent(false);}}>
        <option value="local">本地图割与知识复核</option><option value="vision">外部视觉复核</option></select></label>
      {mode==="vision" && <div className="imaging-consent">
        <button className="btn" disabled={blocked} onClick={()=>{discard();setMode("local");setConsent(false);}}>拒绝外发，使用本地复核</button></div>}
      {initialBoxes.length>0 && <div className="imaging-actions">
        {initialBoxes.length>1 && <label className="field">初稿提示框<select value={boxIndex} onChange={e=>setBoxIndex(Number(e.target.value))}>
          {initialBoxes.map((b,i)=><option key={i} value={i}>{i+1} · [{b.join(", ")})</option>)}</select></label>}
        <button className="btn" disabled={blocked || stale || (mode==="vision" && !consent)} onClick={()=>{
          const roi=initialBoxes[boxIndex] ?? initialBoxes[0];
          setBox(roi);setTool("box");void propose(roi,intent);
        }}>用初稿的框复核</button></div>}
      <p className="small">{neighbor?"来自已保存邻片 "+neighbor.source+"，本片需独立确认。":box?"已保留原图框 ["+box.join(", ")+")":"选择意图后，在影像上拖一个框即可生成建议。"}</p>
      <div className="imaging-actions"><button className="btn" disabled={blocked} aria-pressed={tool==="box"} onClick={chooseReview}>框选区域</button>
        <button className="btn" disabled={blocked} aria-pressed={tool==="pan"} onClick={()=>setTool("pan")}>平移</button>
        {box && <button className="btn" disabled={blocked||stale||(mode==="vision"&&!consent)} onClick={()=>propose(box,intent,neighbor?.source)}>复用此框重新预览</button>}</div>
      {preview && <><ImagingEvidence preview={preview} regions={regions} selected={selected} disabled={blocked||stale}
        onToggle={id=>setSelected(ids=>ids.includes(id)?ids.filter(i=>i!==id):[...ids,id])} onFocus={setFocus}/>
        <div className="imaging-actions"><button className="btn" disabled={blocked||stale} onClick={()=>{setSelected([]);setBrush(new Uint8Array(frame.saved.length));}}>全部保持原样</button>
          {regions.some(r=>r.status==="needs_review") && <button className="btn" disabled={blocked||stale}
            onClick={()=>setSelected(regions.filter(r=>r.add.some(Boolean)||r.remove.some(Boolean)).map(r=>r.region_id))}>预览全部可修改区域</button>}
          {(["brush","eraser"] as const).map(v=><button className="btn" key={v} aria-pressed={tool===v} disabled={blocked||stale}
            onClick={()=>{setTool(v);setComparison("step");setShowMask(true);}}>{v==="brush"?"画笔补入":"画笔擦除"}</button>)}</div>
        {(tool==="brush" || tool==="eraser") && <label className="field">笔刷直径 · {brushSize} px<input type="range" min={1} max={30} value={brushSize} onChange={e=>setBrushSize(+e.target.value)}/></label>}
        <SelectionScore score={scored} error={evaluation.key===selectionKey?evaluation.error ?? "":""} loading={!!selection}/>
        {evaluation.key===selectionKey && evaluation.error && !stale && <button className="btn" onClick={()=>setScoreRetry(v=>v+1)}>重新评分</button>}
        <div className="imaging-actions"><button className="btn btn-primary" disabled={!canSave} onClick={()=>save(false)}>接受并保存本片修改</button>
          <button className="btn" disabled={!canSave||frame.slice_index>=frame.total-1} onClick={()=>save(true)}>保存并继续下一片</button>
          <button className="btn" disabled={blocked} onClick={()=>{discard();setNotice("已丢弃本次预览，原框已保留。");}}>丢弃预览</button></div></>}
      {sourceMatches && <div className="imaging-actions"><button className="btn" disabled={blocked||frame.slice_index===0} onClick={()=>propagate(-1)}>预览前一邻片</button>
        <button className="btn" disabled={blocked||frame.slice_index===frame.total-1} onClick={()=>propagate(1)}>预览后一邻片</button></div>}
      </fieldset>
      <button className="btn" disabled={blocked||changed} onClick={()=>action("finish",async()=>{
        await api.post(versionPath+"/finish",{expected_revision:frame.revision});if(mounted.current)onRefresh();
      })}>完成这次标注</button></>}
    <button className="btn" disabled={!!busy || dirty} onClick={()=>action("export",async()=>{
      const response=await fetch(versionPath+"/export",{headers:{"X-Demo-Role":getRole()}});
      if(!response.ok){const data=await response.json().catch(()=>({}));throw new Error(data.detail || "下载失败 ("+response.status+")");}
      const blob=await response.blob();
      const url=URL.createObjectURL(blob);
      const link=document.createElement("a");link.href=url;link.download=query.case_id+"-v"+query.label_version_id+".zip";
      document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
    })}>下载标注包（NIfTI）</button>
    {busy && <p role="status">{busy==="preview"?"正在检查框内像素与知识证据…":"正在提交…"}</p>}
    {notice && <p className="small" role="status">{notice}</p>}
    {error && <p role="alert" className="guide-error">{error}</p>}
    {stale && <button className="btn" onClick={()=>{
      if(direct && dirty)rebaseBrush.current={edits:brush.slice(),oldKey:brushKey};
      else discard();
      onRefresh();
    }}>{direct && dirty?"在最新修订上重新预览笔迹":"刷新当前修订并保留框"}</button>}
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
  const query={case_id:run.case_id,task_id:run.task_id,label_version_id:run.label_version_id,...location};
  const result=useFrame(findLast && !hasPosition?null:query,reload);
  const [retained,setRetained]=useState<{location:string;frame:LoadedFrame}|null>(null);
  const where=locationKey(location);
  const frame=result.frame ?? (retained?.location===where?retained.frame:undefined);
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
    setRetained({location:where,frame:result.frame});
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
  const lastEdit=history.find(r=>r.propagatable && r.plane===location.plane &&
    r.slice_index===frame?.slice_index && r.label_value===location.label_value);
  const restoredSource:SavedSource|null=lastEdit?.edit_id && lastEdit?.box && lastEdit.intent ?
    {id:lastEdit.edit_id,box:lastEdit.box,intent:lastEdit.edit_goal ?? lastEdit.intent,index:lastEdit.slice_index,
      plane:lastEdit.plane,label:lastEdit.label_value}:null;
  return <div className="guided-editor imaging-page"><header className="editor-heading"><div><span className="eyebrow">{task.modality} · {task.name}</span>
    <h1>{run.case_id}</h1><p>{manualVersion?"初稿来源":"初稿方法"} · {methodTitle(run.method_id)} · 标注版本 #{run.label_version_id}</p></div><Link className="btn" to="/annotation?tab=records">返回我的标注</Link></header>
    <div className="imaging-fields imaging-context"><label className="field">切面<select aria-label="切面" disabled={locked||dirty} value={location.plane} onChange={e=>navigate({...location,plane:e.target.value,slice_index:undefined})}>
      {Object.entries(planes).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label>
      <label className="field">修正类别<select aria-label="修正类别" disabled={locked||dirty} value={location.label_value} onChange={e=>navigate({...location,slice_index:frame?.slice_index,label_value:Number(e.target.value)})}>
      {Object.entries(task.labels).filter(([id])=>Number(id)>0).map(([id,n])=><option key={id} value={id}>{id} · {n}</option>)}</select></label></div>
    {result.error && <div className="guide-error" role="alert">{result.error} <button className="btn" onClick={()=>setReload(v=>v+1)}>重新读取</button></div>}
    {frame ? <fieldset className="imaging-frame-state" disabled={!result.frame}><EditSlice key={where} query={query} frame={frame} onNavigate={navigate}
      history={history} historyError={historyError} neighbor={neighbor?.where===where?neighbor.proposal:null} lastSource={restoredSource ?? source} onLock={setLocked}
      manualVersion={manualVersion} direct={direct} onDirect={setDirect} onDirty={setDirty}
      onSaved={(saved,next)=>{setSource(saved);setNeighbor(null);setReload(v=>v+1);if(next)navigate({...location,slice_index:frame.slice_index+1});}}
      onRefresh={()=>{setSource(null);setHistory([]);setReload(v=>v+1);}} onReopen={id=>onOpen({...run,label_version_id:id},{...location,slice_index:frame.slice_index})}/></fieldset>
      : !result.error && <p role="status">正在读取切片和轮廓…</p>}
    {!manualVersion && run.metadata && <details className="panel imaging-history"><summary>查看初稿推理记录</summary>
      <p>方法 {methodTitle(run.method_id)} · {({fresh:"本次新推理",cached:"缓存结果",simulated:"模拟结果"} as Record<string,string>)[run.metadata.run_mode ?? ""] ?? run.metadata.run_mode ?? "来源未登记"}
        {typeof run.metadata.elapsed_seconds==="number" && " · "+run.metadata.elapsed_seconds.toFixed(3)+" 秒"}</p>
      {run.metadata.geometry && <p>原生体积 {(run.metadata.geometry.orig_shape ?? run.metadata.geometry.shape)?.join(" × ")}，
        标准方向体素间距 {run.metadata.geometry.spacing_mm?.map(v=>Number(v.toFixed(3))).join(" × ")} mm</p>}
      {run.metadata.checkpoint_sha256 && <p className="small">权重 SHA-256 · {run.metadata.checkpoint_sha256}</p>}
    </details>}
  </div>;
}

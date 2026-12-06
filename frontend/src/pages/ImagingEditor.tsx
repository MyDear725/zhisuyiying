import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError, getRole } from "../lib/api";
import { base, compose, decodeRegion, describe, draftBoxes, intents, message, patch, planes, priorComparison, type Box, type DecodedRegion,
  type FrameQuery, type HistoryItem, type ImagingRun, type ImagingTask, type Intent, type LoadedFrame, type Preview,
  type Score, type SliceKey, type Version } from "../lib/imaging";
import { ImagingFrame, useFrame } from "../components/ImagingFrame";
import { ImagingEvidence, SelectionScore } from "../components/ImagingEvidence";
import type { Overlay, Tool } from "../components/SliceViewer";
import { reviewCommand } from "../lib/reviewCommand";
import type { OpenVersion } from "./ImagingStart";

interface Neighbor {source:string;box:Box;intent:Intent}
interface SavedSource {id:string;box:Box;intent:Intent;index:number;plane:string;label:number}
const rules={1:[72,220,164,150],2:[228,92,154,150],3:[255,165,55,175],4:[176,129,255,170]} as Overlay["palette"];
const outlines=[{value:1,color:"#7dffd2"},{value:2,color:"#ff9ac6"},{value:3,color:"#ffb73d"},{value:4,color:"#c9a7ff"}];

interface EditProps {
  frame:LoadedFrame; query:FrameQuery; neighbor:Neighbor|null; lastSource:SavedSource|null;
  onNavigate:(next:SliceKey,neighbor?:Neighbor)=>void; onSaved:(source:SavedSource|null,next:boolean)=>void;
  onRefresh:()=>void; history:HistoryItem[]; historyError:string; onReopen:(version:Version)=>void; onLock:(locked:boolean)=>void;
}
function EditSlice({frame,query,neighbor,lastSource,onNavigate,onSaved,onRefresh,history,historyError,onReopen,onLock}:EditProps) {
  const [box,setBox]=useState<Box|null>(neighbor?.box ?? null);
  const initialBoxes=useMemo(()=>draftBoxes(frame,query),[frame,query.label_value]);
  const scope=typeof frame.coverage==="object" && frame.coverage && "scope" in frame.coverage ? frame.coverage.scope : null;
  const coverageText=scope==="volume"?"整卷推理":scope==="roi" ?
    (initialBoxes.length?`本片本类有 ${initialBoxes.length} 个初稿选框`:"本片本类尚无初稿覆盖"):"";
  const [boxIndex,setBoxIndex]=useState(0);
  const [intent,setIntent]=useState<Intent>(neighbor?.intent ?? "add");
  const [mode,setMode]=useState<"local"|"vision">("local");
  const [instruction,setInstruction]=useState("");
  const [assistantReply,setAssistantReply]=useState("");
  const [consent,setConsent]=useState(false);
  const [tool,setTool]=useState<Tool>("box");
  const [brushSize,setBrushSize]=useState(5);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [regions,setRegions]=useState<DecodedRegion[]>([]);
  const [selected,setSelected]=useState<string[]>([]);
  const [focus,setFocus]=useState("");
  const [brush,setBrush]=useState(()=>new Uint8Array(frame.saved.length));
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
  function discard() {
    generation.current++;setBusy("");setPreview(null);setRegions([]);setSelected([]);setFocus("");setComparison("step");setBrush(new Uint8Array(frame.saved.length));
    setEvaluation({key:""});setStale(false);setTool("box");setRestore("");
  }
  // A navigation or a new box invalidates all outstanding preview and score results.
  async function propose(roi:Box,action:Intent,source?:string,reviewMode=mode) {
    const approved=reviewMode==="vision" && consent;
    if(reviewMode==="vision" && !approved){setNotice("请先勾选本次发送同意。");return;}
    if(approved)setConsent(false);
    const id=++generation.current;
    setError("");setNotice("");setBusy("preview");setPreview(null);setSelected([]);setRegions([]);setFocus("");
    setBrush(new Uint8Array(frame.saved.length));setEvaluation({key:""});setComparison("step");setStale(false);
    try {
      const response=await api.post<Preview>(base+"/corrections/preview",{...query,slice_index:frame.slice_index,
        expected_revision:frame.revision,box:roi,intent:action,mode:reviewMode,consent_external:approved,
        ...(source ? {source_edit_id:source}: {})});
      if(!mounted.current || generation.current!==id)return;
      if(response.base_revision!==frame.revision)throw new Error("预览对应的修订已变化，请刷新当前修订。");
      const candidates=response.regions.map(r=>decodeRegion(r,frame.width,frame.height));
      setPreview(response);setRegions(candidates);
      setSelected(candidates.filter(r=>r.status==="suggested" && (r.add.some(Boolean)||r.remove.some(Boolean))).map(r=>r.region_id));
      setNotice(response.degraded_reason || response.run_mode.includes("fallback")?"视觉复核已降级，请查看实际工具回执。":"预览已生成，可以逐区选择或用画笔调整。");
    } catch(e) {if(mounted.current && generation.current===id) {setError(message(e)+" 当前框已保留。");if(e instanceof ApiError && e.status===409)setStale(true);}}
    finally {if(mounted.current && generation.current===id)setBusy("");}
  }
  useEffect(()=>{discard();setError("");},[frame.revision]);
  useEffect(()=>{
    const timer=setTimeout(()=>{if(neighbor && !readonly)void propose(neighbor.box,neighbor.intent,neighbor.source);},0);
    return ()=>clearTimeout(timer);
  },[]);
  function strokeEnd(changed:boolean) {
    if(!changed)return;
    if(!box)return;
    const next=brush.slice();
    const [x0,y0,x1,y1]=box;
    for(let y=y0;y<y1;y++)for(let x=x0;x<x1;x++){
      const i=y*frame.width+x;
      if(scratch[i]!==composed.mask[i] && !frame.protected?.[i])next[i]=scratch[i]?1:2;
    }
    setBrush(next);
  }
  function interpret() {
    const command=reviewCommand(instruction);
    if(command==="clarify"){setAssistantReply("请确认想做的一项操作：补漏标、去多标、修边界、解释当前区域或保持原样。");return;}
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
    setMode("local");setConsent(false);setTool("box");setIntent(command);setComparison("step");
    setAssistantReply(box?"已用当前框执行本地"+intents[command]+"。":"已选择"+intents[command]+"。请在原图上框住疑问区域。");
    if(box)void propose(box,command,neighbor?.source,"local");
  }
  function requestId(key:string) {
    if(retry.current?.key!==key) retry.current={key,id:crypto.randomUUID()};
    return retry.current.id;
  }
  async function action(label:string,fn:()=>Promise<void>) {
    if(mutation.current)return;
    mutation.current=true;onLock(true);setBusy(label);setError("");setNotice("");
    try{await fn();}catch(e){if(mounted.current){setError(message(e));if(e instanceof ApiError && [409,410].includes(e.status))setStale(true);}}
    finally{mutation.current=false;onLock(false);if(mounted.current)setBusy("");}
  }
  const changed=composed.mask.some((value,i)=>value!==frame.saved[i]);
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
    onNavigate({...query,slice_index:frame.slice_index+delta},{source:lastSource.id,box:lastSource.box,intent:lastSource.intent});
  }
  const sourceMatches=lastSource && lastSource.index===frame.slice_index && lastSource.label===query.label_value && lastSource.plane===query.plane;
  const blocked=!!busy || readonly;
  const canSave=!blocked && !stale && !!scored && changed;
  return <div className="imaging-edit-grid"><div>
    <ImagingFrame frame={frame} query={query} onSlice={i=>onNavigate({...query,slice_index:i})} navLocked={mutation.current}
      tool={comparison==="step"?tool:"pan"} box={box} focus={regions.find(r=>r.region_id===focus)?.bbox}
      disabled={blocked || stale || (tool==="box" && mode==="vision" && !consent)} brushSize={brushSize}
      mask={comparison==="initial"?frame.saved:scratch} showMask={showMask} overlays={overlay}
      onBox={b=>{setBox(b);void propose(b,intent);}} onStrokeEnd={strokeEnd} onStrokeCancel={()=>scratch.set(composed.mask)}>
      <div className="imaging-legend"><span>◯ 当前类别</span><span>＋ 新增</span><span>− 删除</span><span>◇ 保护冲突</span>{comparison==="prior" && <span>◇ 先验差异 {prior?.count} 像素</span>}</div>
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
      <button className="btn" disabled={blocked || restore===""} onClick={()=>action("restore",async()=>{
        await api.post(versionPath+"/restore",{expected_revision:frame.revision,revision:Number(restore),request_id:requestId("restore/"+frame.revision+"/"+restore)});
        if(mounted.current)onSaved(null,false);
      })}>回退到所选修订</button></details>
  </div><aside className="editor-tools imaging-controls">
    <h2>{readonly?"已完成的标注":"单框纠错"}</h2>
    <p className="small">修订 r{frame.revision} · {frame.width} × {frame.height} 像素{coverageText && " · "+coverageText}</p>
    {readonly?<button className="btn btn-primary" disabled={!!busy} onClick={()=>action("reopen",async()=>{
      const result=await api.post<{label_version_id:Version}>(versionPath+"/reopen",{request_id:requestId("reopen/"+query.label_version_id)});
      if(mounted.current)onReopen(result.label_version_id);})}>继续修改 · 派生草稿</button>:<>
      <div className="imaging-actions" aria-label="纠错意图">{Object.entries(intents).map(([v,title])=>
        <button className="btn" key={v} disabled={blocked} aria-pressed={intent===v} onClick={()=>{const next=v as Intent;setIntent(next);setTool("box");if(box && (mode==="local"||consent))void propose(box,next);}}>{title}</button>)}</div>
      <form className="imaging-command" onSubmit={e=>{e.preventDefault();interpret();}}>
        <label className="field">用自己的话说明意图<input value={instruction} maxLength={240} placeholder="例如：这块少了一块" disabled={blocked||stale} onChange={e=>setInstruction(e.target.value)}/></label>
        <button className="btn" type="submit" disabled={blocked||stale||!instruction.trim()}>本地解析意图</button>
        {assistantReply && <p role="status">{assistantReply}</p>}
      </form>
      <label className="field">复核方式<select aria-label="复核方式" disabled={blocked} value={mode} onChange={e=>{discard();setMode(e.target.value as typeof mode);setConsent(false);}}>
        <option value="local">本地图割与知识复核</option><option value="vision">外部视觉复核</option></select></label>
      {mode==="vision" && <div className="imaging-consent"><label><input type="checkbox" disabled={blocked} checked={consent} onChange={e=>{discard();setConsent(e.target.checked);}}/>同意将本次脱敏切片及框内视图发送至配置的视觉服务</label>
        <button className="btn" disabled={blocked} onClick={()=>{discard();setMode("local");setConsent(false);}}>拒绝外发，使用本地复核</button></div>}
      {initialBoxes.length>0 && <div className="imaging-actions">
        {initialBoxes.length>1 && <label className="field">初稿提示框<select value={boxIndex} onChange={e=>setBoxIndex(Number(e.target.value))}>
          {initialBoxes.map((b,i)=><option key={i} value={i}>{i+1} · [{b.join(", ")})</option>)}</select></label>}
        <button className="btn" disabled={blocked || stale} onClick={()=>{
          const roi=initialBoxes[boxIndex] ?? initialBoxes[0];
          setMode("local");setConsent(false);setBox(roi);setTool("box");void propose(roi,intent,undefined,"local");
        }}>用初稿的框复核</button></div>}
      <p className="small">{neighbor?"来自已保存邻片 "+neighbor.source+"，本片需独立确认。":box?"已保留原图框 ["+box.join(", ")+")":"选择意图后，在影像上拖一个框即可生成建议。"}</p>
      <div className="imaging-actions"><button className="btn" disabled={blocked} aria-pressed={tool==="box"} onClick={()=>{setTool("box");setComparison("step");}}>框选区域</button>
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
      <button className="btn" disabled={blocked||changed} onClick={()=>action("finish",async()=>{
        await api.post(versionPath+"/finish",{expected_revision:frame.revision});if(mounted.current)onRefresh();
      })}>完成这次标注</button></>}
    <button className="btn" disabled={!!busy} onClick={()=>action("export",async()=>{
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
    {stale && <button className="btn" onClick={()=>{discard();onRefresh();}}>刷新当前修订并保留框</button>}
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
export default function ImagingEditor({task,run,initial,onOpen}:{task:ImagingTask;run:ImagingRun;initial?:SliceKey;onOpen:OpenVersion}) {
  const storageKey="zsyy.imaging.position/"+run.task_id+"/"+run.case_id+"/"+run.label_version_id;
  const [location,setLocation]=useState<SliceKey>(()=>initial ?? remembered(storageKey,task,run));
  const [findLast,setFindLast]=useState(()=>!initial && !localStorage.getItem(storageKey) && run.resume_slice==null);
  const [reload,setReload]=useState(0);
  const query={case_id:run.case_id,task_id:run.task_id,label_version_id:run.label_version_id,...location};
  const result=useFrame(findLast?null:query,reload);
  const [retained,setRetained]=useState<{location:string;frame:LoadedFrame}|null>(null);
  const where=JSON.stringify(location);
  const frame=result.frame ?? (retained?.location===where?retained.frame:undefined);
  const [locked,setLocked]=useState(false);
  const [source,setSource]=useState<SavedSource|null>(null);
  const [neighbor,setNeighbor]=useState<Neighbor|null>(null);
  const [history,setHistory]=useState<HistoryItem[]>([]);
  const [historyError,setHistoryError]=useState("");
  useEffect(()=>{
    if(!result.frame)return;
    setRetained({location:where,frame:result.frame});
    localStorage.setItem(storageKey,JSON.stringify({...location,slice_index:result.frame.slice_index}));
  },[result.frame,where,storageKey]);
  useEffect(()=>{
    const abort=new AbortController();
    api.get<{history:HistoryItem[]}>(base+"/imaging/versions/"+encodeURIComponent(run.label_version_id)+"/history",abort.signal)
      .then(v=>{
        setHistory(v.history);setHistoryError("");
        if(findLast){
          const last=[...v.history].sort((a,b)=>b.revision-a.revision).find(row=>row.slice_index!=null && row.slice_index>=0 && row.label_value>0 && task.labels[row.label_value] && planes[row.plane]);
          if(last)setLocation({plane:last.plane,label_value:last.label_value,slice_index:last.slice_index});
          setFindLast(false);
        }
      }).catch(e=>{if(!abort.signal.aborted){setHistoryError(message(e));setFindLast(false);}});
    return ()=>abort.abort();
  },[run.label_version_id,reload]);
  function navigate(next:SliceKey,nextNeighbor?:Neighbor) {
    setNeighbor(nextNeighbor ?? null);
    setLocation({plane:next.plane,slice_index:next.slice_index,label_value:next.label_value});
  }
  const lastEdit=history.find(r=>r.propagatable && r.plane===location.plane &&
    r.slice_index===frame?.slice_index && r.label_value===location.label_value);
  const restoredSource:SavedSource|null=lastEdit?.edit_id && lastEdit?.box && lastEdit.intent ?
    {id:lastEdit.edit_id,box:lastEdit.box,intent:lastEdit.intent,index:lastEdit.slice_index,
      plane:lastEdit.plane,label:lastEdit.label_value}:null;
  return <div className="guided-editor imaging-page"><header className="editor-heading"><div><span className="eyebrow">{task.modality} · {task.name}</span>
    <h1>{run.case_id}</h1><p>{run.method_id} · 标注版本 #{run.label_version_id}</p></div><Link className="btn" to="/annotation?tab=records">返回我的标注</Link></header>
    <div className="imaging-fields imaging-context"><label className="field">切面<select aria-label="切面" disabled={locked} value={location.plane} onChange={e=>navigate({...location,plane:e.target.value,slice_index:undefined})}>
      {Object.entries(planes).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label>
      <label className="field">修正类别<select aria-label="修正类别" disabled={locked} value={location.label_value} onChange={e=>navigate({...location,slice_index:frame?.slice_index,label_value:Number(e.target.value)})}>
      {Object.entries(task.labels).filter(([id])=>Number(id)>0).map(([id,n])=><option key={id} value={id}>{id} · {n}</option>)}</select></label></div>
    {run.metadata && <details className="panel imaging-history"><summary>查看初稿推理记录</summary>
      <p>方法 {run.method_id} · {({fresh:"本次新推理",cached:"缓存结果",simulated:"模拟结果"} as Record<string,string>)[run.metadata.run_mode ?? ""] ?? run.metadata.run_mode ?? "来源未登记"}
        {typeof run.metadata.elapsed_seconds==="number" && " · "+run.metadata.elapsed_seconds.toFixed(3)+" 秒"}</p>
      {run.metadata.geometry && <p>原生体积 {(run.metadata.geometry.orig_shape ?? run.metadata.geometry.shape)?.join(" × ")}，
        标准方向体素间距 {run.metadata.geometry.spacing_mm?.map(v=>Number(v.toFixed(3))).join(" × ")} mm</p>}
      {run.metadata.checkpoint_sha256 && <p className="small">权重 SHA-256 · {run.metadata.checkpoint_sha256}</p>}
    </details>}
    {result.error && <div className="guide-error" role="alert">{result.error} <button className="btn" onClick={()=>setReload(v=>v+1)}>重新读取</button></div>}
    {frame ? <fieldset className="imaging-frame-state" disabled={!result.frame}><EditSlice key={where} query={query} frame={frame} onNavigate={navigate}
      history={history} historyError={historyError} neighbor={neighbor} lastSource={restoredSource ?? source} onLock={setLocked}
      onSaved={(saved,next)=>{setSource(saved);setNeighbor(null);setReload(v=>v+1);if(next)navigate({...location,slice_index:frame.slice_index+1});}}
      onRefresh={()=>{setSource(null);setHistory([]);setReload(v=>v+1);}} onReopen={id=>onOpen({...run,label_version_id:id},{...location,slice_index:frame.slice_index})}/></fieldset>
      : !result.error && <p role="status">正在读取切片和轮廓…</p>}
  </div>;
}

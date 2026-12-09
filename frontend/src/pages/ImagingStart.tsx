import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { HugeiconsIcon } from "@hugeicons/react";
import { AiScanIcon, ArrowRight01Icon, PencilEdit02Icon, Upload03Icon } from "@hugeicons/core-free-icons";
import { api, newRequestId } from "../lib/api";
import { base, message, methodTitle, planes, type Catalog, type ImagingCase, type ImagingRun,
  type ImagingTask, type Method, type SliceKey } from "../lib/imaging";
import { ImagingFrame, useFrame } from "../components/ImagingFrame";
import { PrivateImport } from "../components/PrivateImport";
import type { VolumePlane } from "../components/VolumeViewer";
import { archiveUrl, importUrl } from "../lib/privateDatasets";

export type OpenVersion = (run: ImagingRun, location?: SliceKey)=>void;

function isWholeVolume(method:Method) {
  return method.coverage?.scope === "volume" && !method.prompt_requirements?.length;
}

interface MethodPickerProps {
  task:ImagingTask; item:ImagingCase; importing:boolean; onBusy:(running:boolean)=>void; onOpen:OpenVersion;
}

function MethodPicker({task,item,importing,onBusy,onOpen}:MethodPickerProps) {
  const [methods,setMethods]=useState<Method[]|null>(null);
  const [methodId,setMethodId]=useState("");
  const [location,setLocation]=useState<SliceKey>({plane:task.plane || "axial",label_value:Number(Object.keys(task.labels).find(k=>Number(k)>0))});
  const [planeIndices,setPlaneIndices]=useState<Partial<Record<VolumePlane,number>>>({});
  const onBrowse=useCallback((plane:VolumePlane,index:number)=>setPlaneIndices(prev=>prev[plane]===index?prev:{...prev,[plane]:index}),[]);
  const [reload,setReload]=useState(0);
  const [busy,setBusy]=useState(false);
  const [loadError,setLoadError]=useState("");
  const [runError,setRunError]=useState("");
  const [status,setStatus]=useState("");
  const [methodsOpen,setMethodsOpen]=useState(()=>!window.matchMedia("(max-width: 760px)").matches);
  useEffect(()=>{
    const compact=window.matchMedia("(max-width: 760px)");
    const resize=()=>setMethodsOpen(!compact.matches);
    compact.addEventListener("change",resize);
    return ()=>compact.removeEventListener("change",resize);
  },[]);
  const active=useRef(true);
  const locked=useRef(false);
  const pending=useRef<{methodId:string;requestId:string;runId?:string}|null>(null);
  const manualRequest=useRef("");
  const query={task_id:task.task_id,case_id:item.case_id,...location};
  const {shown,error:frameError}=useFrame(query,reload,planeIndices);
  const selected=methods?.find(m=>m.method_id===methodId);
  useEffect(()=>{
    active.current=true;
    const abort=new AbortController();
    setLoadError("");
    api.get<{methods:Method[]}>(base+"/methods?"+new URLSearchParams({task_id:task.task_id,case_id:item.case_id}),abort.signal)
      .then(({methods:registered})=>{
        if(abort.signal.aborted)return;
        const choices=registered.filter(isWholeVolume);
        setMethods(choices);
        const first=choices.find(m=>m.available && m.method_id==="ours_medsam2_bijros") ??
          choices.find(m=>m.available && m.family==="supervised") ?? choices.find(m=>m.available);
        setMethodId(current=>choices.some(m=>m.method_id===current&&m.available)?current:first?.method_id ?? "");
      }).catch(e=>{if(!abort.signal.aborted)setLoadError(message(e));});
    return ()=>{active.current=false;abort.abort();};
  },[task.task_id,item.case_id,reload]);

  async function start() {
    if(locked.current || importing || !selected?.available)return;
    const id=selected.method_id;
    locked.current=true;setBusy(true);onBusy(true);setRunError("");setStatus("正在提交整例分割任务…");
    if(pending.current?.methodId!==id) pending.current={methodId:id,requestId:newRequestId()};
    const receipt=pending.current;
    const poll=(runId:string)=>api.get<ImagingRun>(base+"/segmentation/runs/"+encodeURIComponent(runId));
    try {
      let run=receipt.runId ? await poll(receipt.runId) : await api.post<ImagingRun>(base+"/segmentation/whole-volume-runs",{
        task_id:task.task_id,case_id:item.case_id,method_id:id,request_id:receipt.requestId,
      });
      receipt.runId=run.run_id;
      while(active.current && (run.status==="queued" || run.status==="running")){
        setStatus(run.status==="queued"?"已排队，等待分割整例…":"正在分割整例，完成后将打开编辑器…");
        await new Promise(resolve=>setTimeout(resolve,900));
        if(!active.current)return;
        run=await poll(run.run_id);
      }
      if(!active.current)return;
      if(run.status!=="succeeded" || run.label_version_id==null) {
        pending.current=null;
        throw new Error(run.reason || run.detail || run.error || "这次整例分割没有生成可编辑版本。");
      }
      pending.current=null;
      // Start review in a label actually produced by this method.
      const label=selected.target_ids?.find(v=>v>0) ?? location.label_value;
      onOpen({...run,task_id:task.task_id,case_id:item.case_id,method_id:id},{...location,label_value:label});
    }catch(e){if(active.current){setRunError(e instanceof Error?e.message:String(e));setStatus("");}}
    finally {locked.current=false;if(active.current){setBusy(false);onBusy(false);}}
  }
  async function startManual() {
    if(locked.current || importing)return;
    locked.current=true;setBusy(true);onBusy(true);setRunError("");setStatus("正在建立空白手绘草稿…");
    manualRequest.current ||= newRequestId();
    try {
      const run=await api.post<ImagingRun>(base+"/imaging/manual-drafts",{
        case_id:item.case_id,task_id:task.task_id,request_id:manualRequest.current,
      });
      if(!active.current)return;
      if(run.label_version_id==null)throw new Error("草稿创建后未返回可编辑版本。");
      manualRequest.current="";
      onOpen({...run,case_id:item.case_id,task_id:task.task_id,method_id:"manual_drawing"},location);
    }catch(e){if(active.current){setRunError(e instanceof Error?e.message:String(e));setStatus("");}}
    finally{locked.current=false;if(active.current){setBusy(false);onBusy(false);}}
  }
  const disabled=busy||importing;
  return <div className="imaging-start-grid">
    <div className="imaging-preview"><div className="imaging-preview-heading"><h2>原始影像</h2>
      <label className="preview-plane">预览切面<select aria-label="预览切面" value={location.plane} onChange={e=>setLocation({...location,plane:e.target.value,slice_index:undefined})}>
        {Object.entries(planes).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label></div>
      {shown?.planes ? <ImagingFrame nativeFrames={shown.planes} query={shown.query} frame={shown.frame} tool="pan" disabled navLocked={location.plane!==shown.query.plane} requestedIndex={location.plane===shown.query.plane ? location.slice_index : undefined}
      indices={planeIndices} onBrowse={onBrowse} onSlice={i=>setLocation({...location,slice_index:i})}
      onPlane={(plane,index)=>setLocation({...location,plane,slice_index:index})}/> : <div className="imaging-placeholder" role="status">{frameError || "正在读取原始影像…"}</div>}
      {frameError && <button className="btn" onClick={()=>setReload(v=>v+1)}>重新读取影像</button>}</div>
    <section className="editor-tools imaging-methods"><h2>开始标注</h2>
      <div className="imaging-entry-actions">
        <button className="btn" disabled={disabled} onClick={startManual}><HugeiconsIcon icon={PencilEdit02Icon} aria-hidden size={20}/>从空白手动勾画</button>
        <button className="btn btn-primary" disabled={disabled||!selected?.available||!!loadError} onClick={start}><HugeiconsIcon icon={AiScanIcon} aria-hidden size={20}/>一键分割整例</button>
      </div>
      {status && <p role="status">{status}</p>}
      <details className="method-picker" open={methodsOpen} onToggle={e=>setMethodsOpen(e.currentTarget.open)}>
      <summary>整例分割方法{!methodsOpen && selected && <small>{selected.name || selected.method_id}</small>}</summary>
      <fieldset className="imaging-options"><legend className="sr-only">选择整例分割方法</legend>
        {methods?.map(m=><label key={m.method_id}><input type="radio" name="seg-method" disabled={disabled||!m.available}
          checked={m.method_id===methodId} onChange={()=>{setMethodId(m.method_id);setRunError("");}}/>
          <span><strong>{m.name || m.method_id}</strong>
            <small>{{traditional:"传统方法",supervised:"全监督预训练",few_shot:"少样本预训练"}[m.family] || m.family}{!!m.target_ids?.length && " · "+m.target_ids.length+" 个类别"} · {m.available?"就绪":"不可用"}</small>
            {!!m.missing_target_ids?.length && <small>需另行标注 · {m.missing_target_ids.map(id=>task.labels[String(id)] || id).join("、")}</small>}
            {m.reason && <small>{m.reason}</small>}</span></label>)}
        {!methods && !loadError && <p role="status">正在检查本病例支持的方法…</p>}
        {methods && !methods.some(m=>m.available) && <p>这个病例暂无可运行的整例分割方法。</p>}
      </fieldset>
      {!!selected?.target_ids?.length && <details key={selected.method_id} className="method-coverage">
        <summary>查看所选方法的 {selected.target_ids.length} 个类别</summary><p>{selected.target_ids.map(id=>task.labels[String(id)] || id).join("、")}</p>
      </details>}</details>
      {loadError && <p role="alert" className="guide-error">{loadError} <button onClick={()=>setReload(v=>v+1)}>重新读取方法</button></p>}
      {runError && <p role="alert" className="guide-error">{runError}</p>}
    </section></div>;
}

interface StartProps { catalog:Catalog; requested:string|null; onOpen:OpenVersion; onCatalog:(v:Catalog)=>void }

export default function ImagingStart(props:StartProps) {
  const [params]=useSearchParams();
  if (params.get("import")==="private")
    return <PrivateImport key={props.requested} initial={props.requested} onCatalog={props.onCatalog}/>;
  return <StartWorkspace key={props.requested+"/"+params.get("case")} {...props} requestedCase={params.get("case")}/>;
}

function StartWorkspace({catalog,requested,onOpen,onCatalog,requestedCase}:StartProps & {requestedCase:string|null}) {
  const withCases=catalog.tasks.filter(t=>catalog.cases.some(c=>c.task_id===t.task_id));
  const first=(requested && catalog.tasks.find(t=>t.task_id===requested||t.dataset_id===requested||t.compatible_datasets?.includes(requested))) ||
    withCases.find(t=>t.task_id==="oasis_local") || withCases[0] || catalog.tasks[0];
  const [taskId,setTaskId]=useState(first?.task_id ?? "");
  const task=catalog.tasks.find(t=>t.task_id===taskId);
  const cases=catalog.cases.filter(c=>c.task_id===taskId);
  const [caseId,setCaseId]=useState(requestedCase || "");
  const item=cases.find(c=>c.case_id===caseId) ?? cases[0];
  const [file,setFile]=useState<File|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [fileKey,setFileKey]=useState(0);
  const [inferenceBusy,setInferenceBusy]=useState(false);
  const locked=busy||inferenceBusy;
  async function importTarget() {
    if(!file||!task||locked)return;
    setBusy(true);setError("");
    try {
      const form=new FormData();form.append("task_id",task.task_id);form.append("image",file);
      const result=await api.form<ImagingCase & {available_tasks?:string[]}>(base+"/cases/import-target",form);
      const compatible=[...new Set([task.task_id,...(result.available_tasks ?? [])])];
      const imported=compatible.map(id=>({case_id:result.case_id,task_id:id,name:result.name || file.name}));
      onCatalog({...catalog,cases:[...catalog.cases.filter(c=>c.case_id!==result.case_id),...imported]});
      setCaseId(result.case_id);setFile(null);setFileKey(v=>v+1);
    }catch(e){setError(message(e));}finally{setBusy(false);}
  }
  return <div className="page guided-page imaging-page"><header className="guided-heading imaging-title"><div>
    <h1>影像标注工作台</h1><p>选择病例，从空白勾画或生成整例初稿。</p></div>
    <div className="imaging-actions"><Link className="btn" to={importUrl(task?.private ? taskId : undefined)}>导入数据集</Link>
    <Link className="btn" to="/annotation?tab=records">我的标注 <HugeiconsIcon icon={ArrowRight01Icon} size={16} aria-hidden/></Link></div></header>
    <section className="panel imaging-setup"><div className="imaging-fields">
      <label className="field">标注任务<select aria-label="标注任务" disabled={locked} value={taskId} onChange={e=>{setTaskId(e.target.value);setCaseId("");setFile(null);setFileKey(v=>v+1);setError("");}}>
        {catalog.tasks.map(t=><option value={t.task_id} key={t.task_id}>{t.name} · {t.modality}</option>)}</select></label>
      <label className="field">选择病例<select aria-label="选择病例" disabled={locked||!cases.length} value={item?.case_id ?? ""} onChange={e=>setCaseId(e.target.value)}>
        {!cases.length && <option value="">尚无病例</option>}{cases.map(c=><option key={c.case_id} value={c.case_id}>{c.name || c.case_id}</option>)}</select></label></div>
      {task?.private && <Link className="btn" to={archiveUrl(taskId)}>查看样本进度</Link>}
      {task && !task.private && <details className="imaging-import" open={!cases.length || undefined}><summary><HugeiconsIcon icon={Upload03Icon} size={16} aria-hidden/> 导入目标影像</summary><div className="imaging-actions">
        <label>目标 CT / MRI <input key={fileKey} type="file" disabled={locked} accept=".nii,.nii.gz" onChange={e=>setFile(e.target.files?.[0] ?? null)}/></label>
        <button className="btn" disabled={locked||!file} onClick={importTarget}>{busy?"正在导入…":"导入影像"}</button></div></details>}
      {error && <p role="alert" className="guide-error">{error}</p>}
    </section>
    {task && item && <MethodPicker key={taskId+"/"+item.case_id} task={task} item={item} importing={busy} onBusy={setInferenceBusy} onOpen={onOpen}/>}
    {item && catalog.runs.some(r=>r.case_id===item.case_id && r.task_id===taskId && r.label_version_id!=null) && <section className="panel record-list"><h2>这个病例的已有版本</h2>
      {catalog.runs.filter(r=>r.case_id===item.case_id && r.task_id===taskId && r.label_version_id!=null).map(r=><button className="record-card" key={r.run_id+"/"+r.label_version_id} disabled={locked} onClick={()=>onOpen(r)}>
        <span>版本 #{r.label_version_id} · {methodTitle(r.method_id)}</span><span>{r.completed?"查看完成版":"继续编辑"} →</span></button>)}
    </section>}
    {!!task && <p className="small muted">任务 {task.task_id}{task.protocol==="exclusive"?" · 互斥标签":task.protocol==="overlap"?" · 允许重叠":""}{task.reference_scope?" · "+task.reference_scope:""}</p>}
  </div>;
}

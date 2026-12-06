import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { base, describe, message, planes, type Box, type Catalog, type ImagingCase, type ImagingRun,
  type ImagingTask, type Method, type Point, type SliceKey } from "../lib/imaging";
import { ImagingFrame, useFrame } from "../components/ImagingFrame";

function coverageText(value:unknown) {
  if(value && typeof value==="object" && "scope" in value) return value.scope==="roi"?"仅提示框内":value.scope==="volume"?"整例":describe(value.scope);
  return describe(value);
}

interface SeedRegion {label_value:number;box:Box;foreground_points?:Point[]}

export type OpenVersion = (run: ImagingRun, location?: SliceKey)=>void;

function MethodPicker({task,item,onOpen}:{task:ImagingTask;item:ImagingCase;onOpen:OpenVersion}) {
  const [methods,setMethods]=useState<Method[]>([]);
  const [methodId,setMethodId]=useState("");
  const method=methods.find(row=>row.method_id===methodId);
  const [location,setLocation]=useState<SliceKey>({plane:task.plane || "axial",label_value:Number(Object.keys(task.labels).find(k=>Number(k)>0))});
  const [reload,setReload]=useState(0);
  const query={task_id:task.task_id,case_id:item.case_id,...location};
  const {frame,error:frameError}=useFrame(query,reload);
  const [box,setBox]=useState<Box|null>(null);
  const [seed,setSeed]=useState<Point|null>(null);
  const [regions,setRegions]=useState<SeedRegion[]>([]);
  const [tool,setTool]=useState<"box"|"point"|"pan">("box");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [status,setStatus]=useState("");
  const active=useRef(true);
  const runRetry=useRef<{key:string;id:string;run?:string}|null>(null);
  const locked=useRef(false);
  useEffect(()=>{
    active.current=true;
    const abort=new AbortController();
    api.get<{methods:Method[]}>(base+"/methods?"+new URLSearchParams({task_id:task.task_id,case_id:item.case_id}),abort.signal)
      .then(v=>{setMethods(v.methods);setMethodId(current=>v.methods.some(m=>m.method_id===current&&m.available)?current:v.methods.find(m=>m.available)?.method_id ?? "");})
      .catch(e=>{if(!abort.signal.aborted)setError(message(e));});
    return ()=>{active.current=false;abort.abort();};
  },[task.task_id,item.case_id,reload]);
  const requirements=describe(method?.prompt_requirements);
  const requiresSeed=/seed|foreground.point|种子/i.test(requirements);
  const seeded=method?.method_id==="seeded_region_growing" || requiresSeed;
  const needsBox=seeded || /\bbox\b|bbox|矩形/i.test(requirements);
  const multi=seeded && ["traditional","传统"].includes(method?.family ?? "") && Object.keys(task.labels).filter(id=>Number(id)>0).length>1;
  const draft:SeedRegion|null=box ? {label_value:location.label_value,box,...(seed?{foreground_points:[seed]}:{})} : null;
  const combined=draft ? [...regions.filter(r=>r.label_value!==draft.label_value),draft] : regions;
  const promptReady=!needsBox || ((!!draft || (multi && regions.length>0)) && (!requiresSeed || !draft || !!seed));
  function change(next:SliceKey) {
    if(next.plane!==location.plane || next.slice_index!==location.slice_index)setRegions([]);
    setLocation(next);setBox(null);setSeed(null);setTool("box");
  }
  function addRegion() {
    if(!draft || (requiresSeed && !seed))return;
    setRegions(combined);setBox(null);setSeed(null);setTool("box");
  }
  async function start() {
    if (locked.current || !method || !frame) return;
    locked.current=true;setBusy(true);setError("");setStatus("正在生成初稿…");
    const prompt=multi && regions.length ? {plane:location.plane,slice_index:frame.slice_index,regions:combined}
      : needsBox ? {...location,slice_index:frame.slice_index,box,seed_xy:seed} : {};
    const args={case_id:item.case_id,task_id:task.task_id,method_id:method.method_id,prompt};
    const key=JSON.stringify(args);
    if (runRetry.current?.key!==key) runRetry.current={key,id:crypto.randomUUID()};
    const retry=runRetry.current!;
    try {
      const runPath=base+"/segmentation/runs";
      let run=retry.run ? await api.get<ImagingRun>(runPath+"/"+encodeURIComponent(retry.run))
        : await api.post<ImagingRun>(runPath,{...args,request_id:retry.id});
      retry.run=run.run_id;
      while (active.current && ["queued","running"].includes(run.status ?? "")) {
        setStatus(run.status==="queued" ? "初稿任务已排队…" : "正在运行分割方法…");
        await new Promise(resolve=>setTimeout(resolve,900));
        if(!active.current)return;
        run=await api.get<ImagingRun>(runPath+"/"+encodeURIComponent(run.run_id));
      }
      if(!active.current)return;
      if(run.status==="failed" || run.label_version_id==null) {runRetry.current=null;throw new Error(run.reason || run.detail || run.error || "本次推理未生成初稿。");}
      const openLabel=multi && regions.length && !combined.some(r=>r.label_value===location.label_value)?combined[0].label_value:location.label_value;
      onOpen({...run,task_id:task.task_id,case_id:item.case_id,method_id:method.method_id},{...location,label_value:openLabel,slice_index:frame.slice_index});
    } catch(e) {if(active.current){setError(message(e));setStatus("");}}
    finally {locked.current=false;if(active.current)setBusy(false);}
  }
  return <div className="imaging-start-grid">
    <div>{frame ? <ImagingFrame key={JSON.stringify(location)} query={query} frame={frame}
      tool={needsBox?tool:"pan"} box={box} seed={seed} disabled={busy} navLocked={busy} onSlice={i=>change({...location,slice_index:i})}
      onBox={b=>{setBox(b);setSeed(null);if(seeded)setTool("point");}} onPoint={(x,y)=>{
        if(!box || x<box[0] || x>=box[2] || y<box[1] || y>=box[3]){setError("请把前景种子点放在框内。");return;}
        setError("");setSeed([x,y]);
      }}/> : <div className="imaging-placeholder" role="status">{frameError || "正在读取原始影像…"}</div>}
      {frameError && <button className="btn" onClick={()=>setReload(v=>v+1)}>重新读取影像</button>}</div>
    <section className="editor-tools imaging-methods"><h2>生成分割初稿</h2>
      <div className="imaging-fields"><label className="field">切面<select aria-label="切面" disabled={busy} value={location.plane} onChange={e=>change({...location,plane:e.target.value,slice_index:undefined})}>
        {Object.entries(planes).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label>
        <label className="field">目标类别<select aria-label="目标类别" disabled={busy} value={location.label_value} onChange={e=>change({...location,label_value:Number(e.target.value)})}>
        {Object.entries(task.labels).filter(([v])=>Number(v)>0).map(([v,n])=><option key={v} value={v}>{v} · {n}</option>)}</select></label></div>
      <fieldset className="imaging-options"><legend>分割方法</legend>{methods.map(m=><label key={m.method_id}>
        <input type="radio" name="seg-method" disabled={busy||!m.available} checked={m.method_id===methodId} onChange={()=>{setMethodId(m.method_id);setTool("box");setRegions([]);setBox(null);setSeed(null);}}/>
        <span><strong>{m.name || m.method_id}</strong><small>{[(m.family==="traditional"?"传统方法":m.family==="supervised"?"全监督预训练":m.family),coverageText(m.coverage),m.target_ids?.length?"标签 "+m.target_ids.join("、"):""].filter(Boolean).join(" · ")}</small>
          {m.reason && <small>{m.reason}</small>}</span></label>)}
        {methods.length===0 && <p>尚未载入可用方法。</p>}</fieldset>
      {needsBox && <div className="imaging-prompts"><p>{!box?(regions.length?"本片已加入 "+regions.length+" 个类别。可以运行初稿，也可切换类别继续标记。":"在当前切片拖框，圈住要分割的目标。"):seeded&&!seed?"可在框内点一个确定属于目标的像素，再生成初稿。":"提示已就绪，可运行分割或重新标记。"}</p>
        <div className="imaging-actions"><button className="btn" aria-pressed={tool==="box"} disabled={busy} onClick={()=>setTool("box")}>绘制提示框</button>
          {seeded && <button className="btn" aria-pressed={tool==="point"} disabled={busy||!box} onClick={()=>setTool("point")}>前景种子点</button>}</div>
        <small>{box && "框 "+box.join(", ")} {seed && " · 种子 "+seed.join(", ")}</small></div>}
      {multi && <div className="imaging-region-queue">
        <button className="btn" disabled={busy||!draft||(requiresSeed&&!seed)} onClick={addRegion}>加入此类选框/种子</button>
        {regions.length>0 && <ul aria-label="已加入的类别">{regions.map(region=><li key={region.label_value}>
          <span><strong>{region.label_value} · {task.labels[region.label_value]}</strong>
          <small>框 [{region.box.join(", ")}) · {region.foreground_points?"种子 "+region.foreground_points[0].join(", "):"使用框中心种子"}</small></span>
          <button type="button" className="btn" disabled={busy} aria-label={"移除类别 "+region.label_value} onClick={()=>setRegions(rows=>rows.filter(row=>row.label_value!==region.label_value))}>移除</button>
        </li>)}</ul>}
      </div>}
      {error && <p role="alert" className="guide-error">{error} <button type="button" onClick={()=>setReload(v=>v+1)}>重新加载</button></p>}
      {status && <p role="status">{status}</p>}
      <button className="btn btn-primary start-annotation" disabled={busy||!frame||!method?.available||!promptReady} onClick={start}>生成分割初稿</button>
    </section></div>;
}

export default function ImagingStart({catalog,requested,onOpen,onCatalog}:{catalog:Catalog;requested:string|null;onOpen:OpenVersion;onCatalog:(v:Catalog)=>void}) {
  const first=catalog.tasks.find(t=>t.task_id===requested||t.dataset_id===requested||t.compatible_datasets?.includes(requested ?? "")) ?? catalog.tasks.find(t=>catalog.cases.some(c=>c.task_id===t.task_id)) ?? catalog.tasks[0];
  const [taskId,setTaskId]=useState(first?.task_id ?? "");
  const task=catalog.tasks.find(t=>t.task_id===taskId);
  const cases=catalog.cases.filter(c=>c.task_id===taskId);
  const [caseId,setCaseId]=useState("");
  const item=cases.find(c=>c.case_id===caseId) ?? cases[0];
  const [file,setFile]=useState<File|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [fileKey,setFileKey]=useState(0);
  async function importTarget() {
    if(!file||!task||busy)return;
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
  return <div className="page guided-page imaging-page"><header className="guided-heading"><span className="eyebrow">智溯医影 · 标注工作区</span>
    <h1>选择目标影像</h1><p>选择标注任务，打开库内 CT 或 MRI，也可以导入自己的三维 NIfTI。</p></header>
    <section className="panel imaging-setup"><div className="imaging-fields">
      <label className="field">标注任务<select aria-label="标注任务" disabled={busy} value={taskId} onChange={e=>{setTaskId(e.target.value);setCaseId("");setFile(null);setFileKey(v=>v+1);setError("");}}>
        {catalog.tasks.map(t=><option value={t.task_id} key={t.task_id}>{t.name} · {t.modality}</option>)}</select></label>
      <label className="field">选择病例<select aria-label="选择病例" disabled={busy||!cases.length} value={item?.case_id ?? ""} onChange={e=>setCaseId(e.target.value)}>
        {!cases.length && <option value="">尚无病例</option>}{cases.map(c=><option key={c.case_id} value={c.case_id}>{c.name || c.case_id}</option>)}</select></label></div>
      {task && <details className="imaging-import" open={!cases.length || undefined}><summary>导入目标影像</summary><div className="imaging-actions">
        <label>目标 CT / MRI <input key={fileKey} type="file" disabled={busy} accept=".nii,.nii.gz" onChange={e=>setFile(e.target.files?.[0] ?? null)}/></label>
        <button className="btn" disabled={busy||!file} onClick={importTarget}>{busy?"正在导入…":"导入影像"}</button></div></details>}
      {error && <p role="alert" className="guide-error">{error}</p>}
    </section>
    {task && item && <MethodPicker key={taskId+"/"+item.case_id} task={task} item={item} onOpen={onOpen}/>}
    {!!task && <p className="small muted">任务 {task.task_id}{task.protocol==="exclusive"?" · 互斥标签":task.protocol==="overlap"?" · 允许重叠":""}{task.reference_scope?" · "+task.reference_scope:""}</p>}
    <nav className="imaging-links"><Link to="/annotation?tab=records">我的标注</Link><Link to="/atlas">数据集浏览</Link><Link to="/assistant">助手与模型设置</Link></nav>
  </div>;
}

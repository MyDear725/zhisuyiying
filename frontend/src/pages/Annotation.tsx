import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, setRole } from "../lib/api";
import { base, message, methodTitle, type Catalog, type ImagingRun } from "../lib/imaging";
import AnnotationEditor, { type AnnotationCase, type AnnotationRun } from "./AnnotationEditor";
import ImagingStart, { type OpenVersion } from "./ImagingStart";
import ImagingEditor from "./ImagingEditor";
import "./Annotation.css";
import "./Imaging.css";

export interface Capabilities {
  assistants:{id:string;name:string;available:boolean;description:string}[];
  engines:{id:string;name:string;configured:boolean;note:string}[];
  recommendation:string;llm_model:string;vision_configured?:boolean;vision_model?:string;
}

// A records tab can outlive a deployment. Only replace a stale list, never an open editor.
function useCurrentRecordsBuild(onList:boolean) {
  useEffect(()=>{
    if(!onList)return;
    const entry=document.querySelector<HTMLScriptElement>('script[type="module"][src^="/assets/"]');
    if(!entry)return;
    const controller=new AbortController();
    async function checkBuild(){
      if(document.hidden)return;
      const before=window.location.href;
      try {
        const response=await fetch("/index.html",{cache:"no-store",signal:controller.signal});
        if(!response.ok)return;
        const html=new DOMParser().parseFromString(await response.text(),"text/html");
        const next=html.querySelector('script[type="module"][src^="/assets/"]')?.getAttribute("src");
        if(next && next!==entry?.getAttribute("src") && !controller.signal.aborted && before===window.location.href){
          window.location.reload();
        }
      } catch { /* A transient network error must not block the list. */ }
    }
    void checkBuild();
    document.addEventListener("visibilitychange",checkBuild);
    return ()=>{controller.abort();document.removeEventListener("visibilitychange",checkBuild);};
  },[onList]);
}

function LegacyRecords({version}:{version:string|null}) {
  const [params,setParams]=useSearchParams();
  const [cases,setCases]=useState<AnnotationCase[]>([]);
  const [runs,setRuns]=useState<AnnotationRun[]>([]);
  const [active,setActive]=useState<AnnotationRun|null>(null);
  const [medsam,setMedsam]=useState(false);
  const [error,setError]=useState("");
  const [refresh,setRefresh]=useState(0);
  const slice=params.get("slice"),label=params.get("label");
  useEffect(()=>{
    setRole("teacher");
    const abort=new AbortController();
    setError("");setActive(null);
    Promise.all([api.get<AnnotationCase[]>(base+"/assistant/cases",abort.signal),
      api.get<AnnotationRun[]>(base+"/workflow/runs",abort.signal)]).then(async([items,rows])=>{
      setCases(items);setRuns(rows);
      if(version) {
        const found=rows.find(r=>[r.label_version_id,r.reviewed_label_id].some(id=>id!=null && String(id)===version))
          ?? await api.get<AnnotationRun>(base+"/workflow/versions/"+encodeURIComponent(version),abort.signal);
        if(!abort.signal.aborted)setActive({...found,
          ...(slice && /^\d+$/.test(slice)?{initial_index:Math.max(0,Number(slice)-1)}:{}),
          ...(label && /^\d+$/.test(label)?{resume_class:Number(label)}:{})});
      }
    }).catch(e=>{if(!abort.signal.aborted)setError(message(e));});
    api.get<Capabilities>(base+"/assistant/capabilities",abort.signal).then(c=>setMedsam(c.engines.some(e=>e.id==="medsam"&&e.configured))).catch(()=>{});
    return ()=>abort.abort();
  },[version,slice,label,refresh]);
  const item=cases.find(c=>c.id===active?.case_id);
  if(version && active && item)return <AnnotationEditor key={active.id+"/"+version} item={item} run={active} medsam={medsam}
    onVersion={(id,i,v)=>setParams({tab:"records",version:String(id),slice:String(i+1),label:String(v)})}
    onBack={()=>setParams({tab:"records"})} onFinished={()=>{}}/>;
  return <section className="panel record-list"><h2>历史标注</h2>
    {error && <p className="guide-error" role="alert">{error} <button onClick={()=>setRefresh(v=>v+1)}>重试</button></p>}
    {version && !active && !error && <p role="status">正在打开历史版本…</p>}
    {active && !item && <p role="alert">这个版本的病例尚未载入。</p>}
    {!version && !runs.length && <p>暂无历史标注。</p>}
    {runs.map(r=><button key={r.id} className="record-card" disabled={r.label_version_id==null}
      onClick={()=>setParams({tab:"records",version:String(r.reviewed_label_id??r.label_version_id)})}>
      <span><strong>{cases.find(c=>c.id===r.case_id)?.display_name??r.case_id}</strong>
      <small>{r.reviewed_label_id?`复核版 #${r.reviewed_label_id}`:`草稿 #${r.label_version_id??"—"}`}
        {r.base_version_id?` · 源自 #${r.base_version_id}`:""} · {r.method} {r.created_at && " · "+new Date(r.created_at).toLocaleString("zh-CN")}</small>
      <small>{r.reviewed_label_id?"已完成":r.status==="failed"?"运行失败":r.saved_count?`已存 ${r.saved_count} 片 · 上次第 ${(r.resume_slice??0)+1} 片`:"待复核"}
        {r.resume_class?` · 标签 ${r.resume_class}`:""}</small></span><span>{r.reviewed_label_id?"查看或继续修改":"继续标注"} →</span></button>)}
  </section>;
}
export default function Annotation() {
  const [params,setParams]=useSearchParams();
  const records=params.get("tab")==="records";
  const legacy=records?params.get("version"):null;
  const version=params.get("imaging_version");
  useCurrentRecordsBuild(records && !legacy && !version);
  const [catalog,setCatalog]=useState<Catalog|null>(null);
  const [error,setError]=useState("");
  const [reload,setReload]=useState(0);
  useEffect(()=>{
    setRole("teacher");
    const abort=new AbortController();
    setError("");
    api.get<Catalog>(base+"/imaging/tasks",abort.signal).then(setCatalog).catch(e=>{if(!abort.signal.aborted)setError(message(e));});
    return ()=>abort.abort();
  },[records,reload,version]);
  const open:OpenVersion=(run,location)=>{
    setCatalog(c=>c ? {...c,runs:[run,...c.runs.filter(r=>String(r.label_version_id)!==String(run.label_version_id))]}:c);
    const q:Record<string,string>={tab:"records",imaging_version:String(run.label_version_id),case:run.case_id,task:run.task_id,method:run.method_id};
    if(location){q.plane=location.plane;q.label=String(location.label_value);if(location.slice_index!=null)q.slice=String(location.slice_index+1);}
    setParams(q);
  };
  if(legacy)return <LegacyRecords version={legacy}/>;
  const openRun=catalog?.runs.find(r=>String(r.label_version_id)===version) ??
    (version && params.get("case") && params.get("task") ? {case_id:params.get("case")!,task_id:params.get("task")!,method_id:params.get("method") || "",label_version_id:version,run_id:""} : undefined);
  const openTask=catalog?.tasks.find(t=>t.task_id===openRun?.task_id);
  if(version && openRun && openTask) {
    return <ImagingEditor key={openRun.task_id+"/"+openRun.case_id+"/"+version} task={openTask} run={openRun} onOpen={open}/>;
  }
  const failure=error && <p className="guide-error" role="alert">{error} <button className="btn" onClick={()=>setReload(v=>v+1)}>重新读取任务</button></p>;
  if(!records && catalog && !version)return <ImagingStart catalog={catalog} onCatalog={setCatalog} requested={params.get("dataset")} onOpen={open}/>;
  return <div className="page guided-page imaging-page"><header className="guided-heading imaging-title"><div>
    <h1>{records?"我的标注":"影像标注工作台"}</h1>{records && <p>按病例和初稿方法找到版本，继续上次的标注。</p>}</div>{records && <Link className="btn" to="/annotation">开始新标注</Link>}</header>
    {failure}{!catalog && !error && <p role="status">正在读取标注任务…</p>}
    {version && catalog && !openTask && <p role="alert">未找到这个版本的任务。</p>}
    {records && <><section className="panel record-list imaging-records"><h2>CT / MRI 标注</h2>
      {catalog?.runs.map((r:ImagingRun)=><button key={r.run_id+"/"+r.label_version_id} className="record-card" disabled={r.label_version_id==null} onClick={()=>open(r)}>
        <span><strong>{catalog.cases.find(c=>c.case_id===r.case_id && c.task_id===r.task_id)?.name || r.case_id}</strong>
          <small>{catalog.tasks.find(t=>t.task_id===r.task_id)?.name} · {methodTitle(r.method_id)}{r.metadata?.generation && " · 微调第 "+r.metadata.generation+" 轮"} · 版本 #{r.label_version_id}</small></span>
          <span>{r.completed?"查看完成版":"继续标注"} →</span></button>)}
      {catalog?.runs.length===0 && <p>暂无标注版本。<Link to="/annotation">开始新标注</Link></p>}</section>
      <LegacyRecords version={null}/></>}
  </div>;
}

import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, setRole } from "../lib/api";
import AnnotationEditor, { type AnnotationCase, type AnnotationRun } from "./AnnotationEditor";
import "./Annotation.css";
import AnnotationAssistant from "../components/AnnotationAssistant";
import AtlasUpload from "../components/AtlasUpload";
import SliceNavigator from "../components/SliceNavigator";

export interface Capabilities {assistants:{id:string;name:string;available:boolean;description:string}[];engines:{id:string;name:string;configured:boolean;note:string}[];recommendation:string;llm_model:string}
export default function Annotation(){
 const [params,setParams]=useSearchParams();const records=params.get("tab")==="records";
 const requestedVersion=records?params.get("version"):null;
 const [cases,setCases]=useState<AnnotationCase[]>([]);const [dataset,setDataset]=useState("");const [caseId,setCaseId]=useState("");
 const [cap,setCap]=useState<Capabilities|null>(null);const [engine,setEngine]=useState("retrieval_label_transfer_v1");
 const [runs,setRuns]=useState<AnnotationRun[]>([]);const [active,setActive]=useState<AnnotationRun|null>(null);
 const [previewIndex,setPreviewIndex]=useState(0);
 useEffect(()=>{setPreviewIndex(cases.find(c=>c.id===caseId)?.initial_slice??0);},[caseId,cases]);
 const [busy,setBusy]=useState(false);const [error,setError]=useState("");
 const chosen=cases.find(c=>c.id===caseId);const activeCase=cases.find(c=>c.id===active?.case_id);const medsam=!!cap?.engines.find(e=>e.id==="medsam")?.configured;
 const biJros=dataset==="oasis_local"&&!!cap?.engines.find(e=>e.id==="bi_jros")?.configured;
 useEffect(()=>{if(dataset!=="oasis_local"&&engine==="bi_jros")setEngine(medsam?"medsam":"retrieval_label_transfer_v1");},[dataset,engine,medsam]);
 const defaultEngine=(id:string,c:Capabilities|null)=>id==="oasis_local"&&c?.engines.some(e=>e.id==="bi_jros"&&e.configured)?"bi_jros":c?.engines.some(e=>e.id==="medsam"&&e.configured)?"medsam":"retrieval_label_transfer_v1";
 useEffect(()=>{
  setActive(null);
  if(!records)return;
  let current=true;
  setRole("teacher");
  api.get<AnnotationRun[]>("/api/admin/workflow/runs").then(async items=>{
   if(!current)return;
   setRuns(items);setError("");
   if(requestedVersion){
    const match=items.find(row=>[row.label_version_id,row.reviewed_label_id].some(id=>id!=null&&String(id)===requestedVersion));
    const opened=match??await api.get<AnnotationRun>(`/api/admin/workflow/versions/${encodeURIComponent(requestedVersion)}`);
    const selectedSlice=params.get("slice"),selectedLabel=params.get("label");
    if(current)setActive({...opened, ...(selectedSlice&&/^\d+$/.test(selectedSlice)?{initial_index:Number(selectedSlice)-1}:{}),
     ...(selectedLabel&&/^\d+$/.test(selectedLabel)?{resume_class:Number(selectedLabel)}:{})});
   }
  }).catch(e=>{if(current)setError(e.message);});
  return ()=>{current=false;};
 },[records,requestedVersion,params]);
 const refresh=()=>api.get<AnnotationRun[]>("/api/admin/workflow/runs").then(setRuns);
 useEffect(()=>{setRole("teacher");Promise.all([api.get<AnnotationCase[]>("/api/admin/assistant/cases"),api.get<Capabilities>("/api/admin/assistant/capabilities"),api.get<AnnotationRun[]>("/api/admin/workflow/runs")]).then(([items,c,history])=>{
  setCases(items);setCap(c);setRuns(history);const first=items.find(x=>x.dataset_id===params.get("dataset"))??items.find(x=>x.dataset_id==="oasis_local")??items[0];setDataset(first?.dataset_id??"");setCaseId(first?.id??"");setEngine(defaultEngine(first?.dataset_id??"",c));
 }).catch(e=>setError(e.message));},[]);
 const start=async(selectedEngine=engine)=>{if(!chosen||busy)return;setBusy(true);setError("");try{const r=await api.post<AnnotationRun>("/api/admin/assistant/start",{case_id:caseId,engine:selectedEngine,request_id:crypto.randomUUID()});setActive({...r,initial_index:previewIndex});await refresh();}catch(e){setError((e as Error).message);throw e;}finally{setBusy(false);}};
 if(active&&activeCase&&active.label_version_id)return <AnnotationEditor key={active.id} item={activeCase} run={active} medsam={medsam} onVersion={(id,index,value)=>setParams({tab:"records",version:String(id),slice:String(index+1),label:String(value)})} onBack={()=>{setActive(null);if(requestedVersion){const list=new URLSearchParams(params);list.delete("version");setParams(list,{replace:true});}void refresh();}} onFinished={()=>{void refresh();}}/>;
 const groups=[...new Set(cases.map(c=>c.dataset_id))].filter(id=>id!=="uploaded_brain");
 const atlasMode=params.get("mode")==="atlas";
 return <div className="page guided-page"><header className="guided-heading"><span className="eyebrow">智溯医影 · 标注工作区</span><h1>{records?"接着上次继续":atlasMode?"按参考样例分割":"今天，想标注哪一例？"}</h1><p>{records?"草稿和已完成的标注都在这里。" :atlasMode?"用已有标注引导新病例的整例分割。":"选择库内病例，或用自己的标注样例分割另一例影像。"}</p></header>{error&&<div className="guide-error" role="alert">{error}</div>}
 {!records&&<nav className="atlas-mode-nav" aria-label="标注入口"><Link aria-current={!atlasMode?"page":undefined} to="/annotation">标注库内病例</Link><Link aria-current={atlasMode?"page":undefined} to="/annotation?mode=atlas">按参考样例分割</Link></nav>}
 {records?<section className="panel record-list">{runs.length?runs.map(r=><button key={r.id} className="record-card" disabled={!r.label_version_id} onClick={()=>setParams({tab:"records",version:String(r.reviewed_label_id??r.label_version_id)})}><span><strong>{cases.find(c=>c.id===r.case_id)?.display_name??r.case_id}</strong> <small>{r.reviewed_label_id?`复核版 #${r.reviewed_label_id}`:`草稿 #${r.label_version_id??"—"}`}{r.base_version_id?` · 源自 #${r.base_version_id}`:""} · {r.created_at?new Date(r.created_at).toLocaleString("zh-CN"):""}</small><small>{r.method==="bi_jros_atlas"?"单样例配准分割":r.method==="bi_jros"?"Bi-JROS 全脑多标签":r.method==="medsam"?"MedSAM 单目标":"参考迁移"} · {r.reviewed_label_id?"已完成":r.status==="failed"?"运行失败":r.saved_count?"已存草稿":r.method==="medsam"?"尚未保存轮廓":"已生成候选，待修正"}{r.saved_count?` · 已存 ${r.saved_count} 片 · 上次第 ${(r.resume_slice??0)+1} 片`:""}{r.resume_class?` · 标签 ${r.resume_class}`:""}</small></span><span>{r.reviewed_label_id?"查看或继续修改":r.method==="medsam"&&!r.saved_count?"打开空任务":"继续标注"} →</span></button>):<p>还没有标注记录。<Link to="/annotation">开始第一例</Link></p>}</section>:atlasMode?<AtlasUpload configured={!!cap?.engines.find(e=>e.id==="bi_jros")?.configured} cases={cases.filter(c=>c.dataset_id==="oasis_local")} onReady={async r=>{const items=await api.get<AnnotationCase[]>("/api/admin/assistant/cases");setCases(items);setActive(r);void refresh().catch(e=>setError(e.message));}}/>:<>
 <div className="dataset-picks">{groups.map(id=><button key={id} disabled={busy} className={`dataset-pick ${dataset===id?"selected":""}`} onClick={()=>{setDataset(id);setEngine(defaultEngine(id,cap));setCaseId(cases.find(c=>c.dataset_id===id)!.id);}}><span className="dataset-icon">{id==="oasis_local"?"◉":"◌"}</span><span><strong>{id==="oasis_local"?"OASIS 全脑影像":"MSD 海马影像"}</strong><small>{cases.filter(c=>c.dataset_id===id).length} 例可标注 · {id==="oasis_local"?"全脑 MRI":"局部 MRI"}</small></span><span>{dataset===id?"✓":""}</span></button>)}</div>
 <div className="guided-start-grid"><section className="case-preview"><div className="preview-label">{chosen?.dataset_id==="oasis_local"?"全脑 MRI · 冠状面":"海马 MRI · 矢状面"}</div>{chosen?<img key={chosen.id} src={`/api/thumbs/${chosen.id}/${previewIndex}.png`} alt="所选病例原始MRI预览，不含参考标签"/>:<p>正在读取影像…</p>}<span className="preview-caption">原始影像 · 第 {previewIndex+1} 张 · 不含答案轮廓</span></section>
 <section className="start-controls"><label className="field">选择病例<select aria-label="选择病例" disabled={busy} value={caseId} onChange={e=>setCaseId(e.target.value)}>{cases.filter(c=>c.dataset_id===dataset).map(c=><option key={c.id} value={c.id}>{c.id}</option>)}</select></label><details><summary>让助手帮我选择标注方式</summary><AnnotationAssistant context={{stage:"choose",dataset_id:dataset}} disabled={busy||!chosen} execute={async(name)=>{const engines:Record<string,string>={start_bijros:"bi_jros",start_medsam:"medsam",start_reference:"retrieval_label_transfer_v1"};const selected=engines[name];if(!selected)throw new Error("请先选择病例并开始标注");if(selected==="bi_jros"&&!biJros)throw new Error("当前病例或模型不支持Bi-JROS");if(selected==="medsam"&&!medsam)throw new Error("MedSAM尚未配置");setEngine(selected);await start(selected);return selected==="medsam"?"影像已打开，等待你画框；尚未运行分割。":"分割完成，已打开结果，请逐类检查。";}}/></details><h2>怎么开始？</h2>
 <div className="engine-choices"><label className={!biJros?"unavailable":""}><input type="radio" name="engine" disabled={busy||!biJros} checked={engine==="bi_jros"} onChange={()=>setEngine("bi_jros")}/><span><strong>Bi-JROS 自动分割整例 · 可切换标签</strong><small>{biJros?"分割整套 OASIS 脑 MRI，再选择前景标签进行局部修正。":"仅支持已配置权重的OASIS全脑数据"}</small></span></label><details key={dataset} open={!biJros||engine!=="bi_jros"}><summary>其他标注方式（单目标或对照实验）</summary><label className={!medsam?"unavailable":""}><input type="radio" name="engine" disabled={busy||!medsam} checked={engine==="medsam"} onChange={()=>setEngine("medsam")}/><span><strong>MedSAM 框选当前切片 · 单目标</strong><small>{medsam?"在一张切片上圈出目标，得到一个轮廓。可以继续框选追加，也可以丢弃后重画。":"MedSAM未配置，可在助手设置查看接入方式"}</small></span></label><label><input type="radio" name="engine" disabled={busy} checked={engine==="retrieval_label_transfer_v1"} onChange={()=>setEngine("retrieval_label_transfer_v1")}/><span><strong>从参考影像迁移轮廓</strong><small>检索相似切片并投票，得到一张合并前景掩膜。可用来对照传统方法。</small></span></label></details></div>
 <div className="start-assistant"><span className="assistant-avatar">溯</span><p>{engine==="bi_jros"?"我会先生成整例候选，进入后选标签，再点“少画了一块”“多画了一块”或“边界不对”。":engine==="medsam"?"接下来直接看影像。在目标周围拖出一个框，松手后我来勾画，你再检查和修正。":"我会根据参考影像生成候选轮廓，并直接带你查看结果。"}</p></div><button className="btn btn-primary start-annotation" disabled={busy||!chosen} onClick={()=>void start().catch(()=>{})}>{busy?"正在准备影像和轮廓…":"开始标注 →"}</button><p className="small muted">草稿随时可继续。完成后可下载 NIfTI 标注文件。</p><Link className="quiet-link" to="/assistant">助手与模型设置</Link></section></div>{chosen&&<SliceNavigator caseId={chosen.id} total={chosen.n_slices} index={previewIndex} onSelect={setPreviewIndex} disabled={busy}/>}<p className="dataset-footnote">{chosen?.reference_note}</p></>}
 </div>;
}

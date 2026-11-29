import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, setRole } from "../lib/api";
import AnnotationEditor, { type AnnotationCase, type AnnotationRun } from "./AnnotationEditor";
import "./Annotation.css";
import AnnotationAssistant from "../components/AnnotationAssistant";
import SliceNavigator from "../components/SliceNavigator";

export interface Capabilities {assistants:{id:string;name:string;available:boolean;description:string}[];engines:{id:string;name:string;configured:boolean;note:string}[];recommendation:string;llm_model:string}
export default function Annotation(){
 const [params]=useSearchParams();const records=params.get("tab")==="records";
 const [cases,setCases]=useState<AnnotationCase[]>([]);const [dataset,setDataset]=useState("");const [caseId,setCaseId]=useState("");
 const [cap,setCap]=useState<Capabilities|null>(null);const [engine,setEngine]=useState("retrieval_label_transfer_v1");
 const [runs,setRuns]=useState<AnnotationRun[]>([]);const [active,setActive]=useState<AnnotationRun|null>(null);
 const [previewIndex,setPreviewIndex]=useState(0);
 useEffect(()=>{setPreviewIndex(cases.find(c=>c.id===caseId)?.initial_slice??0);},[caseId,cases]);
 const [busy,setBusy]=useState(false);const [error,setError]=useState("");
 const chosen=cases.find(c=>c.id===caseId);const activeCase=cases.find(c=>c.id===active?.case_id);const medsam=!!cap?.engines.find(e=>e.id==="medsam")?.configured;
 const biJros=dataset==="oasis_local"&&!!cap?.engines.find(e=>e.id==="bi_jros")?.configured;
 useEffect(()=>{if(dataset!=="oasis_local"&&engine==="bi_jros")setEngine(medsam?"medsam":"retrieval_label_transfer_v1");},[dataset,engine,medsam]);
 const refresh=()=>api.get<AnnotationRun[]>("/api/admin/workflow/runs").then(setRuns);
 useEffect(()=>{setRole("teacher");Promise.all([api.get<AnnotationCase[]>("/api/admin/assistant/cases"),api.get<Capabilities>("/api/admin/assistant/capabilities"),api.get<AnnotationRun[]>("/api/admin/workflow/runs")]).then(([items,c,history])=>{
  setCases(items);setCap(c);setRuns(history);const first=items.find(x=>x.dataset_id===params.get("dataset"))??items.find(x=>x.dataset_id==="oasis_local")??items[0];setDataset(first?.dataset_id??"");setCaseId(first?.id??"");setEngine(c.engines.find(e=>e.id==="medsam")?.configured?"medsam":"retrieval_label_transfer_v1");
 }).catch(e=>setError(e.message));},[]);
 const start=async(selectedEngine=engine)=>{if(!chosen||busy)return;setBusy(true);setError("");try{const r=await api.post<AnnotationRun>("/api/admin/assistant/start",{case_id:caseId,engine:selectedEngine,request_id:crypto.randomUUID()});setActive({...r,resume_slice:previewIndex});await refresh();}catch(e){setError((e as Error).message);throw e;}finally{setBusy(false);}};
 if(active&&activeCase&&active.label_version_id)return <AnnotationEditor key={active.id} item={activeCase} run={active} medsam={medsam} onBack={()=>{setActive(null);void refresh();}} onFinished={()=>{void refresh();}}/>;
 const groups=[...new Set(cases.map(c=>c.dataset_id))];
 return <div className="page guided-page"><header className="guided-heading"><span className="eyebrow">智溯医影 · 标注工作区</span><h1>{records?"接着上次继续":"今天，想标注哪一例？"}</h1><p>{records?"草稿和已完成的标注都在这里。":"选一例影像，我会打开工具陪你完成。无需安排执行步骤。"}</p></header>{error&&<div className="guide-error" role="alert">{error}</div>}
 {records?<section className="panel record-list">{runs.length?runs.map(r=><button key={r.id} className="record-card" disabled={!r.label_version_id} onClick={()=>setActive(r)}><span><strong>{r.case_id}</strong><small>{r.reviewed_label_id?"已完成":"草稿 · 等你继续"}</small></span><span>{r.reviewed_label_id?"查看结果":"继续标注"} →</span></button>):<p>还没有标注记录。<Link to="/annotation">开始第一例</Link></p>}</section>:<>
 <div className="dataset-picks">{groups.map(id=><button key={id} disabled={busy} className={`dataset-pick ${dataset===id?"selected":""}`} onClick={()=>{setDataset(id);setCaseId(cases.find(c=>c.dataset_id===id)!.id);}}><span className="dataset-icon">{id==="oasis_local"?"◉":"◌"}</span><span><strong>{id==="oasis_local"?"OASIS 全脑影像":"MSD 海马影像"}</strong><small>{cases.filter(c=>c.dataset_id===id).length} 例可标注 · {id==="oasis_local"?"全脑 MRI":"局部 MRI"}</small></span><span>{dataset===id?"✓":""}</span></button>)}</div>
 <div className="guided-start-grid"><section className="case-preview"><div className="preview-label">{chosen?.dataset_id==="oasis_local"?"全脑 MRI · 冠状面":"海马 MRI · 矢状面"}</div>{chosen?<img key={chosen.id} src={`/api/thumbs/${chosen.id}/${previewIndex}.png`} alt="所选病例原始MRI预览，不含参考标签"/>:<p>正在读取影像…</p>}<span className="preview-caption">原始影像 · 第 {previewIndex+1} 张 · 不含答案轮廓</span></section>
 <section className="start-controls"><AnnotationAssistant context={{stage:"choose",dataset_id:dataset}} disabled={busy||!chosen} execute={async(name)=>{const engines:Record<string,string>={start_bijros:"bi_jros",start_medsam:"medsam",start_reference:"retrieval_label_transfer_v1"};const selected=engines[name];if(!selected)throw new Error("请先选择病例并开始标注");if(selected==="bi_jros"&&!biJros)throw new Error("当前病例或模型不支持Bi-JROS");if(selected==="medsam"&&!medsam)throw new Error("MedSAM尚未配置");setEngine(selected);await start(selected);return selected==="medsam"?"影像已打开，等待你画框；尚未运行分割。":"分割完成，已打开结果，请逐类检查。";}}/><label className="field">选择病例<select aria-label="选择病例" disabled={busy} value={caseId} onChange={e=>setCaseId(e.target.value)}>{cases.filter(c=>c.dataset_id===dataset).map(c=><option key={c.id} value={c.id}>{c.id}</option>)}</select></label><h2>怎么开始？</h2>
 <div className="engine-choices"><label className={!biJros?"unavailable":""}><input type="radio" name="engine" disabled={busy||!biJros} checked={engine==="bi_jros"} onChange={()=>setEngine("bi_jros")}/><span><strong>Bi-JROS 自动分割整例 <em>实验</em></strong><small>{biJros?"无需框选 · OASIS 14类预测 · 逐类修正并保留原始结果":"仅支持已配置权重的OASIS全脑数据"}</small></span></label><label className={!medsam?"unavailable":""}><input type="radio" name="engine" disabled={busy||!medsam} checked={engine==="medsam"} onChange={()=>setEngine("medsam")}/><span><strong>我框一下，AI 帮我画 {medsam&&<em>推荐</em>}</strong><small>{medsam?"MedSAM 真实模型 · 框选当前切片即可生成轮廓":"MedSAM未配置，可在助手设置查看接入方式"}</small></span></label><label><input type="radio" name="engine" disabled={busy} checked={engine==="retrieval_label_transfer_v1"} onChange={()=>setEngine("retrieval_label_transfer_v1")}/><span><strong>先给我一份参考轮廓</strong><small>传统检索迁移基线 · 生成整例候选后人工修正</small></span></label></div>
 <div className="start-assistant"><span className="assistant-avatar">溯</span><p>{engine==="bi_jros"?"我会先运行Bi-JROS整例分割，再打开多类结果。你可以查看原始预测，或选择类别后用画笔修正。":engine==="medsam"?"接下来直接看影像。在目标周围拖出一个框，松手后我来勾画，你再检查和修正。":"我会根据参考影像生成候选轮廓，并直接带你查看结果。"}</p></div><button className="btn btn-primary start-annotation" disabled={busy||!chosen} onClick={()=>void start().catch(()=>{})}>{busy?"正在准备影像和轮廓…":"开始标注 →"}</button><p className="small muted">草稿随时可继续。完成后可下载 NIfTI 标注文件。</p><Link className="quiet-link" to="/assistant">助手与模型设置</Link></section></div>{chosen&&<SliceNavigator caseId={chosen.id} total={chosen.n_slices} index={previewIndex} onSelect={setPreviewIndex} disabled={busy}/>}<p className="dataset-footnote">{chosen?.reference_note}</p></>}
 </div>;
}

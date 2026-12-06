import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, setRole } from "../lib/api";
import type { Capabilities } from "./Annotation";
import "./Annotation.css";
export default function AssistantSettings(){
 const [cap,setCap]=useState<Capabilities|null>(null);const [selected,setSelected]=useState(localStorage.getItem("zsyy.assistant")??"local");
 const [error,setError]=useState("");
 useEffect(()=>{setRole("teacher");api.get<Capabilities>("/api/admin/assistant/capabilities").then(c=>{setCap(c);if(!c.assistants.find(a=>a.id===selected)?.available){setSelected("local");localStorage.setItem("zsyy.assistant","local");}}).catch(e=>setError(e.message));},[]);
 return <div className="page guided-page"><header className="guided-heading"><span className="eyebrow">一个助手 · 清楚分工</span><h1>助手与模型设置</h1><p>在这里选择助手、查看模型是否可用。具体病例的纠错在标注工作台进行。</p></header>{error&&<div className="guide-error" role="alert">{error}</div>}
 <div className="settings-grid"><section className="panel"><h2>选择助手</h2><p className="small muted">{cap?.recommendation}</p>{cap?.assistants.map(a=><label className="assistant-option" key={a.id}><input type="radio" name="assistant" disabled={!a.available} checked={selected===a.id} onChange={()=>{setSelected(a.id);localStorage.setItem("zsyy.assistant",a.id);}}/><span><strong>{a.name} {!a.available&&"· 未配置"}</strong><small>{a.description}</small></span></label>)}<p className="small muted">本地助手提供固定流程引导，不冒充大语言模型。大模型仅接收任务文字、工作流状态与工具回执，不上传MRI。</p></section>
 <section className="panel"><h2>分割工具</h2>{cap?.engines.map(e=><div className="model-card" key={e.id}><strong>{e.name}</strong><span className={e.configured?"available":"muted"}>{e.configured?"已配置":"尚不可用"}</span><p>{e.note}</p></div>)}<p className="small muted">已配置表示文件或服务配置存在。模型加载、推理失败会明确提示。</p></section></div>
 <details className="panel"><summary>开发者接入设置</summary><p>建议保留单助手，需要可恢复任务与人工暂停点时再引入LangGraph。当前有兼容Chat Completions tools 的工具调用接口，不让语言模型自动审批标签。</p><pre>ZSYY_AGENT_BASE_URL=https://你的服务/v1{"\n"}ZSYY_AGENT_MODEL=你的模型名{"\n"}ZSYY_AGENT_API_KEY=仅写入本机.env{"\n\n"}ZSYY_MODEL_PYTHON=PyTorch环境/python.exe{"\n"}ZSYY_MEDSAM_SOURCE=MedSAM源码目录{"\n"}ZSYY_MEDSAM_CHECKPOINT=medsam_vit_b.pth</pre><p>修改后重启服务。密钥不要写入前端或提交Git。</p><Link to="/admin?tab=datasets">高级数据管理</Link> · <Link to="/home">旧版学习模块</Link></details><Link className="btn btn-primary" to="/annotation">返回标注</Link></div>;
}

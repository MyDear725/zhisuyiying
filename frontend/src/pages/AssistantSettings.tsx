import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, setRole } from "../lib/api";
import type { Capabilities } from "./Annotation";
import "./Annotation.css";

export default function AssistantSettings() {
  const [cap,setCap]=useState<Capabilities|null>(null);
  const [selected,setSelected]=useState(localStorage.getItem("zsyy.assistant") ?? "local");
  const [error,setError]=useState("");
  useEffect(()=>{
    setRole("teacher");
    const abort=new AbortController();
    api.get<Capabilities>("/api/admin/assistant/capabilities",abort.signal).then(value=>{
      setCap(value);
      if(!value.assistants.some(a=>a.id===selected && a.available)){
        setSelected("local");localStorage.setItem("zsyy.assistant","local");
      }
    }).catch(e=>{if(!abort.signal.aborted)setError(e.message);});
    return ()=>abort.abort();
  },[]);
  return <div className="page guided-page"><header className="guided-heading">
    <span className="eyebrow">智溯医影 · 标注工作区</span><h1>助手与模型设置</h1>
    <p>分割方法生成初稿。局部纠错助手根据你选中的类别、切片和框给出建议，由你逐处确认。</p></header>
    {error && <div className="guide-error" role="alert">{error}</div>}
    <div className="settings-grid">
      <section className="panel"><h2>局部复核</h2><p>工作台默认用本地图割和知识条目检查框内像素。</p>
        <div className="model-card"><strong>外部视觉服务</strong>
          <span className={cap?.vision_configured?"available":"muted"}>{cap?.vision_configured===true?"已配置":cap?.vision_configured===false?"尚未配置":"配置状态未提供"}</span>
          {cap?.vision_model && <p>服务端模型 · {cap.vision_model}</p>}
          <p>在纠错页选择“外部视觉复核”，勾选本次发送同意后，助手才会发送脱敏视图。实际调用结果显示在本次工具回执中。</p></div>
        <details><summary>视觉服务配置</summary><p className="small">在后端本机环境或 .env 中配置兼容 Chat Completions 的图像模型，修改后重启服务。</p>
          <pre>ZSYY_VISION_BASE_URL=https://你的服务/v1{"\n"}ZSYY_VISION_MODEL=视觉模型名{"\n"}ZSYY_VISION_API_KEY=本机密钥</pre>
          <p className="small muted">未单独指定的视觉配置项沿用对应的 ZSYY_AGENT 配置。API 密钥仅保存在服务端。</p></details>
      </section>
      <section className="panel"><h2>按病例查看分割方法</h2><p>先选 CT 或 MRI 标注任务，再打开一份目标影像。方法目录会显示匹配的权重、提示要求、覆盖范围，以及暂不可用的原因。</p>
        <Link className="btn btn-primary" to="/annotation">选择任务与病例</Link>
      </section></div>
    <details className="panel"><summary>历史标注的文字助手与工具</summary>
      <p>以下选择仅用于历史标注编辑器中的文字助手。</p>
      {cap?.assistants.map(a=><label className="assistant-option" key={a.id}>
        <input type="radio" name="legacy-assistant" disabled={!a.available} checked={selected===a.id}
          onChange={()=>{setSelected(a.id);localStorage.setItem("zsyy.assistant",a.id);}}/>
        <span><strong>{a.name} {!a.available && "· 未配置"}</strong><small>{a.description}</small></span></label>)}
      {cap?.engines.map(e=><div className="model-card" key={e.id}><strong>{e.name}</strong>
        <span className={e.configured?"available":"muted"}>{e.configured?"已配置":"尚不可用"}</span><p>{e.note}</p></div>)}
      <Link to="/annotation?tab=records">打开历史标注</Link> · <Link to="/home">旧版学习模块</Link>
    </details><Link className="quiet-link" to="/admin?tab=datasets">高级数据管理</Link>
  </div>;
}

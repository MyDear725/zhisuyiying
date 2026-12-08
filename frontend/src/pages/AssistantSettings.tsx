import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, setRole } from "../lib/api";
import type { Capabilities } from "./Annotation";
import "./AssistantSettings.css";

type Profile = { id:number; name:string; base_url:string; model:string; has_key:boolean; created_at:string };
type Connections = { mode:"local"|"llm"; active_id:number|null; profiles:Profile[] };
const emptyForm = { name:"", base_url:"", model:"", api_key:"" };
const ROOT = "/api/admin/assistant";
export default function AssistantSettings() {
  const [cap,setCap] = useState<Capabilities|null>(null);
  const [connections,setConnections] = useState<Connections|null>(null);
  const [formOpen,setFormOpen] = useState(false);
  const [editing,setEditing] = useState<Profile|null>(null);
  const [clearKey,setClearKey] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  useEffect(()=>{if(formOpen) formRef.current?.scrollIntoView({block:"center",behavior:"auto"});},[formOpen,editing]);
  const [form,setForm] = useState(emptyForm);
  const [busy,setBusy] = useState("");
  const [error,setError] = useState("");
  const [notice,setNotice] = useState("");
  const [tests,setTests] = useState<Record<number,string>>({});
  const [question,setQuestion] = useState("");
  const [reply,setReply] = useState("");
  const load = async () => {
    const [c,p] = await Promise.all([api.get<Capabilities>(ROOT+"/capabilities"),api.get<Connections>(ROOT+"/profiles")]);
    setCap(c); setConnections(p);
  };
  useEffect(()=>{setRole("teacher");void load().catch(e=>setError(e.message));},[]);
  const run = async (id:string, task:()=>Promise<void>) => {
    setBusy(id);setError("");setNotice("");
    try {await task();} catch(e) {setError((e as Error).message);} finally {setBusy("");}
  };
  const active = connections?.profiles.find(p=>p.id===connections.active_id);
  const isLLM = connections?.mode==="llm";
  const choose = (mode:"local"|"llm", profile?:Profile) => void run("select",async()=>{
    const result = await api.post<Connections>(ROOT+"/selection",{mode,profile_id:profile?.id??connections?.active_id});
    setConnections(result); setReply("");
    setNotice(mode==="local"?"已切换为内置操作指引":"已启用“"+(profile?.name??active?.name)+"”，标注页将使用这条配置。");
  });
  const save = (e:FormEvent) => {
    e.preventDefault();
    void run("save",async()=>{
      const result = editing
        ? await api.put<Connections>(`${ROOT}/profiles/${editing.id}`,{...form,api_key:clearKey?"":form.api_key||null})
        : await api.post<Connections>(ROOT+"/profiles",form);
      setConnections(result);setForm(emptyForm);setFormOpen(false);setReply("");setEditing(null);setClearKey(false);setTests({});
      setNotice(editing?"配置已更新，请重新测试连接。":"已保存到配置历史并启用。可点击“测试连接”确认服务可用。");
    });
  };
  const add = () => {setEditing(null);setForm(emptyForm);setClearKey(false);setFormOpen(true);};
  const edit = (p:Profile) => {setEditing(p);setForm({name:p.name,base_url:p.base_url,model:p.model,api_key:""});setClearKey(false);setFormOpen(true);};
  const remove = (p:Profile) => {
    if(!window.confirm(`删除“${p.name}”的配置？${connections?.active_id===p.id?"当前助手将切换为内置操作指引。":""}`))return;
    void run("delete",async()=>{setConnections(await api.del<Connections>(`${ROOT}/profiles/${p.id}`));if(editing?.id===p.id){setEditing(null);setFormOpen(false);setForm(emptyForm);}setReply("");setNotice("配置已删除。");});
  };
  const test = (profile:Profile) => void run("test-"+profile.id,async()=>{
    try {
      const r = await api.post<{message:string}>(`${ROOT}/profiles/${profile.id}/test`);
      setTests(t=>({...t,[profile.id]:"连接成功"}));setNotice(profile.name+"："+r.message);
    } catch(e) {setTests(t=>({...t,[profile.id]:"连接失败"}));throw e;}
  });
  const ask = (e:FormEvent) => {e.preventDefault();void run("ask",async()=>{
    const r=await api.post<{reply:string}>(ROOT+"/message",{assistant:"active",message:question});setReply(r.reply);
  });};
  return <div className="page ai-settings">
    <header className="ai-settings-heading"><div><span className="eyebrow">连接你的工作方式</span><h1>助手与模型</h1><p>保存常用模型连接，在标注工作台中进行文字问答和视觉复核。</p></div><Link className="btn" to="/annotation">返回标注 →</Link></header>
    {error&&<div className="ai-feedback ai-feedback-error" role="alert">{error}{!connections&&<button className="btn" onClick={()=>void run("load",load)}>重新加载</button>}</div>}
    {notice&&<div className="ai-feedback" role="status">{notice}</div>}
    {!connections&&!error&&<p role="status">正在读取模型配置…</p>}
    <div className="ai-settings-layout"><div className="ai-main-column">
      <section className="ai-section"><div className="ai-section-heading"><div><span className="ai-step">01 / 对话</span><h2>选择你的助手</h2></div><span className="ai-status">{connections?(isLLM?"大模型已启用":"内置指引已启用"):"读取中"}</span></div>
        <div className="ai-mode-grid">
          <button type="button" className={`ai-mode ${connections&&!isLLM?"is-selected":""}`} disabled={!!busy||!connections} aria-pressed={!!connections&&!isLLM} onClick={()=>choose("local")}><span className="ai-mode-symbol" aria-hidden="true">Aa</span><strong>内置操作指引</strong><span>固定操作提示与快捷指令，打开就能用。</span><small>无需 API · 不运行语言模型</small></button>
          <button type="button" className={`ai-mode ${isLLM?"is-selected":""}`} disabled={!!busy||!connections} aria-expanded={formOpen} onClick={add}><span className="ai-mode-symbol" aria-hidden="true">✧</span><strong>大模型助手</strong><span>连接你自己的模型服务，获得文字解答。</span><small>添加服务地址、模型名和 API Key →</small></button>
        </div>
        {formOpen&&<form ref={formRef} className="ai-connection-form" onSubmit={save}>
          <div className="ai-section-heading"><h3>{editing?"编辑大模型连接":"添加大模型连接"}</h3><button className="link-btn" type="button" disabled={!!busy} onClick={()=>{setFormOpen(false);setForm(emptyForm);}}>取消</button></div>
          <div className="ai-form-grid"><label>备注名称<input autoFocus required maxLength={80} placeholder="例如：日常标注助手" value={form.name} disabled={!!busy} onChange={e=>setForm({...form,name:e.target.value})}/></label>
          <label>模型名<input required maxLength={160} placeholder="填写服务商提供的模型 ID" value={form.model} disabled={!!busy} onChange={e=>setForm({...form,model:e.target.value})}/></label></div>
          <label>服务地址<input type="url" required maxLength={500} placeholder="https://你的服务地址/v1" value={form.base_url} disabled={!!busy} onChange={e=>setForm({...form,base_url:e.target.value})}/><small>填写兼容 Chat Completions 的接口基础地址，通常包含 /v1。</small></label>
          <label>API Key <span className="ai-optional">服务无需密钥时可留空</span><input type="password" autoComplete="new-password" spellCheck={false} maxLength={4096} placeholder={editing?"留空保留已保存的密钥":"输入服务密钥"} value={form.api_key} disabled={!!busy||clearKey} onChange={e=>setForm({...form,api_key:e.target.value})}/></label>
          {editing?.has_key&&<label className="ai-clear-key"><input type="checkbox" checked={clearKey} onChange={e=>setClearKey(e.target.checked)} disabled={!!busy}/>清除原密钥（服务不需要密钥时）</label>}
          <div className="ai-form-footer"><small>配置保存在本机，密钥不会在历史列表中显示。</small><button className="btn btn-primary" disabled={!!busy} type="submit">{busy==="save"?"正在保存…":editing?"保存修改":"保存并使用"}</button></div>
        </form>}
      </section>
      <section className="ai-section ai-history-section"><div className="ai-section-heading"><div><span className="ai-step">已保存的连接</span><h2>配置历史 <span className="ai-count">{connections?.profiles.length??0}</span></h2></div><button className="btn" disabled={!!busy||!connections} onClick={add}>＋ 添加配置</button></div>
        {!connections?.profiles.length?<div className="ai-empty"><strong>把常用模型保存在这里</strong><p>添加一次，下次直接点击“使用”，不用重复输入。</p></div>:<div className="ai-history-scroll" tabIndex={0} aria-label="模型配置历史表"><table className="ai-history-table"><thead><tr><th scope="col">名称 / 备注</th><th scope="col">状态</th><th scope="col">服务地址</th><th scope="col">模型名</th><th scope="col">密钥</th><th scope="col">操作</th></tr></thead><tbody>{connections.profiles.map(p=><tr key={p.id} className={isLLM&&active?.id===p.id?"is-active":""}>
          <td><strong>{p.name}</strong></td><td><span className={`ai-table-status ${isLLM&&active?.id===p.id?"enabled":""}`}>{isLLM&&active?.id===p.id?"已启用":"未启用"}</span>{tests[p.id]&&<small className={tests[p.id]==="连接失败"?"ai-test-error":""}>{tests[p.id]}</small>}</td>
          <td className="ai-url-cell" title={p.base_url}>{p.base_url}</td><td>{p.model}</td><td><span className="ai-key-mask">{p.has_key?"••••••••":"未设置"}</span></td>
          <td><div className="ai-table-actions"><button className="btn" disabled={!!busy} onClick={()=>test(p)}>{busy==="test-"+p.id?"测试中…":"测试连接"}</button><button className="btn" disabled={!!busy} onClick={()=>isLLM&&active?.id===p.id?choose("local"):choose("llm",p)}>{isLLM&&active?.id===p.id?"停用":"使用"}</button><button className="btn" disabled={!!busy} onClick={()=>edit(p)}>编辑</button><button className="btn ai-delete" disabled={!!busy} onClick={()=>remove(p)}>删除</button></div></td>
        </tr>)}</tbody></table></div>}

      </section>
      {isLLM&&active&&<section className="ai-section"><div className="ai-section-heading"><div><span className="ai-step">当前连接 · {active.name}</span><h2>试着问一句</h2></div></div><form onSubmit={ask}><label className="ai-question">操作问题<textarea required rows={3} maxLength={2000} value={question} onChange={e=>setQuestion(e.target.value)} placeholder="例如：框选之后应该怎样修正轮廓？" disabled={!!busy}/></label><button className="btn btn-primary" disabled={!!busy||!question.trim()}>{busy==="ask"?"正在回复…":"发送问题"}</button></form>{reply&&<div className="ai-reply" role="status">{reply}</div>}<p className="ai-note">仅发送你输入的文字，不上传 MRI 影像。测试连接和提问会调用所选服务。</p></section>}
    </div><aside className="ai-model-column">
      <section className="ai-section"><span className="ai-step">02 / 视觉复核</span><h2>在工作台中查看影像</h2><p className="ai-intro">{isLLM&&active?`当前使用「${active.name}」：${active.model}`:cap?.vision_configured?`使用服务端视觉配置：${cap.vision_model}`:"尚未启用视觉服务，请在上方添加并启用支持图像输入的模型。"}</p><p className="ai-note">模型需要支持图像输入。点击“发送给视觉模型 API”即可提问；框选、重试和相邻片复核也会请求当前视觉模型，由模型给出明确的修改轮廓。上方“测试连接”只验证文字接口，视觉能力以工作台的实际回执为准。</p><Link className="btn" to="/annotation">打开多器官工作台 →</Link><details className="ai-advanced"><summary>服务端备用配置</summary><p>没有启用历史连接时，沿用服务器的 ZSYY_VISION 配置；未单独指定的项沿用 ZSYY_AGENT。启用上方连接后，文字和视觉请求都使用该条配置。</p></details></section>
      <section className="ai-section ai-about"><h3>按任务选择分割方法</h3><p>在工作台中选择 CT 或 MRI 任务和影像，即可查看匹配的分割方法、权重状态及覆盖范围，也可以直接从空白手动勾画。</p><p>模型服务用于问答和复核；生成整例初稿的分割工具仍在本机独立配置。</p></section>
      <section className="ai-section"><span className="ai-step">02 / 影像</span><h2>影像分割工具</h2><p className="ai-intro">与对话助手独立配置，用于生成影像轮廓。</p>{cap?.engines.map(e=><div className="ai-engine" key={e.id}><div><strong>{e.name}</strong><span className={`ai-engine-state ${e.configured?"ready":""}`}>{e.configured?"已配置":"未就绪"}</span></div><p>{e.note}</p></div>)}<p className="ai-note">已配置不代表推理已通过验证，实际结果以执行反馈为准。</p>
      <details className="ai-advanced"><summary>如何接入 MedSAM</summary><p>在项目 .env 中填写本机路径后重启服务：</p><pre>ZSYY_MODEL_PYTHON=PyTorch环境/python.exe{"\n"}ZSYY_MEDSAM_SOURCE=MedSAM源码目录{"\n"}ZSYY_MEDSAM_CHECKPOINT=权重路径</pre></details></section>
      <section className="ai-section ai-about"><h3>两种能力，清楚分工</h3><p><strong>对话助手</strong>解释操作方法，常用快捷指令由工作台执行。</p><p><strong>分割工具</strong>接收影像和选框，输出待复核的轮廓。</p><p>连接大模型，不会自动启用 MedSAM。</p></section>
      <nav className="ai-extra-links" aria-label="其他设置"><Link to="/admin?tab=datasets">高级数据管理 ↗</Link><Link to="/home">旧版学习模块 ↗</Link></nav>
    </aside></div>
  </div>;
}

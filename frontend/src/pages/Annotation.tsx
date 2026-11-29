import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, getRole, setRole } from "../lib/api";
import { ErrorBox } from "../components/common";

interface Run {
  id: string; case_id: string; instruction: string; status: string; error?: string;
  label_version_id?: number; reviewed_label_id?: number;
  steps: { skill: string; status: string; detail: string }[];
}
const STATUS: Record<string, string> = { planned: "计划待执行", running: "执行中", awaiting_review: "等待人工复核", reviewed: "已复核", rejected: "已驳回", failed: "失败", done: "完成", pending: "待执行", waiting: "等待人工", ready: "可导出验证" };

export default function Annotation() {
  const [role, setR] = useState(getRole());
  const [cases, setCases] = useState<string[]>([]);
  const [caseId, setCaseId] = useState("");
  const [instruction, setInstruction] = useState("生成海马候选标注，人工复核后导出");
  const [runs, setRuns] = useState<Run[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = runs.find(r => r.id === selected);
  const refresh = async () => setRuns(await api.get<Run[]>("/api/admin/workflow/runs"));
  useEffect(() => { const h = () => setR(getRole()); window.addEventListener("zsyy-role", h); return () => window.removeEventListener("zsyy-role", h); }, []);
  useEffect(() => {
    if (role !== "teacher") return;
    Promise.all([api.get<{ case_id: string }[]>("/api/exercises?dataset=msd_task04_hippocampus"), api.get<Run[]>("/api/admin/workflow/runs")])
      .then(([items, history]) => { const ids = [...new Set(items.map(x => x.case_id))]; setCases(ids); setCaseId(ids[0] ?? ""); setRuns(history); setSelected(history[0]?.id ?? null); })
      .catch(e => setError(e.message));
  }, [role]);
  const act = async (action: () => Promise<Run>) => {
    setBusy(true); setError(null);
    try { const r = await action(); setSelected(r.id); await refresh(); }
    catch (e) { setError((e as Error).message); await refresh().catch(() => {}); }
    finally { setBusy(false); }
  };
  return <div className="page annotation-page">
    <div className="page-head"><span className="eyebrow">Annotation workflow · December demo</span><h1>智能标注工作台</h1><p>智溯医影 · 从候选生成到人工复核，让标注过程可追溯。</p></div>
    <div className="annotation-strip"><span>01 选择影像</span><span>02 生成候选</span><span>03 人工修正</span><span>04 导出与验证</span></div>
    {role !== "teacher" ? <div className="panel"><p>进入标注工作台需要切换到教师 / 标注员演示角色。</p><button className="btn btn-primary" onClick={() => setRole("teacher")}>进入标注模式</button></div> : <>
      {error && <ErrorBox error={error} />}
      <div className="annotation-grid">
        <section className="panel"><h2>创建标注任务</h2>
          <label className="field">海马影像<select value={caseId} onChange={e => setCaseId(e.target.value)} disabled={busy}>{cases.map(id => <option key={id}>{id}</option>)}</select></label>
          <label className="field">任务说明<textarea rows={3} maxLength={1000} value={instruction} onChange={e => setInstruction(e.target.value)} /></label>
          <p className="small muted">当前为固定技能工作流：任务说明用于记录，不会被解析为任意操作。模型不会自动审核标签。</p>
          <div className="notice"><strong>检索标签迁移基线 · 可运行</strong><p>使用参考库影像及标签，排除目标影像；并非 Bi-JROS 或 one-shot 实验。</p></div>
          <p className="small muted">Bi-JROS · 待适配权重。预训练 encoder 不等于完整可用的海马分割模型。</p>
          <button className="btn btn-primary" disabled={busy || !caseId || !instruction.trim()} onClick={() => act(() => api.post<Run>("/api/admin/workflow/plan", { case_id: caseId, instruction }))}>生成执行计划</button>
          {!cases.length && <p>暂无可用影像，请先运行数据初始化脚本。</p>}
        </section>
        <section className="panel"><h2>执行轨迹</h2>{run ? <>
          <p><strong>{run.case_id}</strong> · {STATUS[run.status] ?? run.status}</p><p>{run.instruction}</p>
          <ol className="annotation-steps">{run.steps.map(step => <li key={step.skill}><span className="tag">{STATUS[step.status] ?? step.status}</span><p>{step.detail}</p></li>)}</ol>
          {run.error && <p role="alert">{run.error}</p>}
          {run.status === "planned" && <button className="btn btn-primary" disabled={busy} onClick={() => act(() => api.post<Run>(`/api/admin/workflow/runs/${run.id}/execute`))}>{busy ? "正在生成，请稍候…" : "执行候选生成"}</button>}
          {run.label_version_id && <Link className="btn btn-primary" to={`/admin?tab=labels&case=${encodeURIComponent(run.case_id)}&label=${run.reviewed_label_id ?? run.label_version_id}`}>打开标签 · 修正 / 复核 / 导出</Link>}
          <p className="small muted">任务 ID：{run.id}</p>
        </> : <p className="muted">选择影像并生成计划后，这里展示每一步的状态。</p>}</section>
      </div>
      <section className="panel"><h2>任务记录</h2><button className="btn btn-small" disabled={busy} onClick={() => refresh().catch(e => setError(e.message))}>刷新记录</button><div className="table-wrap"><table className="table"><thead><tr><th>影像</th><th>任务说明</th><th>状态</th><th>操作</th></tr></thead><tbody>{runs.map(r => <tr key={r.id}><td>{r.case_id}</td><td>{r.instruction}</td><td>{STATUS[r.status] ?? r.status}</td><td><button className="btn btn-small" disabled={busy} onClick={() => setSelected(r.id)}>查看</button></td></tr>)}</tbody></table></div></section>
    </>}
  </div>;
}

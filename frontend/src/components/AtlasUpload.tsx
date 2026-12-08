import { useEffect, useRef, useState } from "react";
import { api, newRequestId } from "../lib/api";
import type { AnnotationCase, AnnotationRun } from "../pages/AnnotationEditor";
import AnnotationAssistant from "./AnnotationAssistant";

interface Props {
  cases: AnnotationCase[];
  configured: boolean;
  onReady: (run: AnnotationRun) => Promise<void>;
}

export default function AtlasUpload({ cases, configured, onReady }: Props) {
  const [reference, setReference] = useState<File | null>(null);
  const [labels, setLabels] = useState<File | null>(null);
  const [target, setTarget] = useState<File | null>(null);
  const [uploadTarget, setUploadTarget] = useState(false);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const requestId = useRef(newRequestId());
  const submitting = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const caseId = selected || cases[0]?.id || "";

  const ready = !!(configured && reference && labels && (uploadTarget ? target : caseId));
  async function submit() {
    if (submitting.current) throw new Error("配准正在进行");
    if (!ready || !reference || !labels) throw new Error("请选好参考影像、配套标签和目标病例，并确认已配置 Bi-JROS。");
    const form = new FormData();
    form.append("reference", reference);
    form.append("reference_labels", labels);
    form.append("request_id", requestId.current);
    if (uploadTarget && target) form.append("target", target);
    else form.append("case_id", caseId);
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      const run = await api.form<AnnotationRun>("/api/admin/assistant/atlas-transfer", form);
      if (mounted.current) await onReady(run);
    } catch (err) {
      setError((err as Error).message);
      throw err;
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return <section className="panel atlas-upload"><form onSubmit={e => { e.preventDefault(); void submit().catch(() => {}); }}
    onChange={() => { requestId.current = newRequestId(); setError(""); }}>
    <h2>用一例标注分割新影像</h2>
    <p>选一份画过的脑 MRI 和配套标签，再选另一例 MRI。助手会把参考标签配准到新影像，打开逐类复核工作台。</p>
    <fieldset disabled={busy}>
      <legend>已标注的参考病例</legend>
      <label className="field">参考 MRI<input type="file" required accept=".nii,.nii.gz" onChange={e => setReference(e.target.files?.[0] ?? null)} /></label>
      <label className="field">配套分割标签<input type="file" required accept=".nii,.nii.gz" onChange={e => setLabels(e.target.files?.[0] ?? null)} /></label>
    </fieldset>
    <fieldset disabled={busy}>
      <legend>待分割的目标病例</legend>
      <div className="atlas-target-options">
        <label><input type="radio" checked={!uploadTarget} onChange={() => {setUploadTarget(false); setTarget(null);}} /> 选择库内 OASIS</label>
        <label><input type="radio" checked={uploadTarget} onChange={() => setUploadTarget(true)} /> 上传目标 MRI</label>
      </div>
      {uploadTarget ? <label className="field">目标 MRI<input type="file" required accept=".nii,.nii.gz" onChange={e => setTarget(e.target.files?.[0] ?? null)} /></label>
        : <label className="field">目标病例<select value={caseId} onChange={e => setSelected(e.target.value)}>{cases.map(c => <option key={c.id}>{c.id}</option>)}</select></label>}
    </fieldset>
    <p className="small muted">支持 .nii 和 .nii.gz。参考与目标需已预处理到相同的 OASIS 网格（RAS 方向 160 × 192 × 224，1 mm）。目标只需影像。推理使用本机 CUDA。</p>
    {error && <p className="guide-error" role="alert">{error}</p>}
    {!configured && <p>请先在“助手与模型”配置 Bi-JROS 权重。</p>}
    <button className="btn btn-primary" disabled={busy || !ready}>
      {busy ? "正在校验文件并配准参考标签…" : "按参考标签分割"}
    </button>
    {busy && <p role="status">完成后会自动打开目标影像。</p>}
  </form>
  <details className="reference-details"><summary>让助手引导这次分割</summary>
    <AnnotationAssistant context={{stage:"atlas", inputs_ready:ready}} disabled={busy} execute={async name => {
      if (name !== "start_atlas_transfer") throw new Error("该操作不适用于上传的样例");
      await submit();
      return "单样例配准已完成，已打开待复核的候选标签。";
    }} />
  </details></section>;
}

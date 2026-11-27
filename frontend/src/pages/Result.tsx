// 结果反馈：原图、学生掩膜、标准掩膜、叠加对照、指标与规则反馈
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { StaticSlice, type Layer } from "../components/StaticSlice";
import { AssistTag, Disclaimer, ErrorBox, HINT_ZH, Loading, ModeTag, fmtDice, fmtTime, useAsync, axisOf } from "../components/common";
import { api, type AttemptResult, type ResultSlice, type SlicePayload } from "../lib/api";
import { b64ToBytes } from "../lib/mask";
import { COLORS, rgba } from "../lib/render";

export default function Result() {
  const { attemptId } = useParams();
  const nav = useNavigate();
  const { data, error, loading, reload, setData } = useAsync(() => api.get<AttemptResult>(`/api/attempts/${attemptId}/result`), [attemptId]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  if (loading && !data) return <div className="page"><Loading /></div>;
  if (error) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>;
  if (!data) return null;
  const r = data;
  const s = r.summary;

  const toggleMistake = async () => {
    setBusy(true);
    try {
      if (r.exercise.mistake) await api.del(`/api/bookmarks/${r.exercise.id}/mistake`);
      else await api.put(`/api/bookmarks/${r.exercise.id}/mistake`);
      setData({ ...r, exercise: { ...r.exercise, mistake: !r.exercise.mistake } });
      setMsg(r.exercise.mistake ? "已从错题本移除" : "已加入错题本，可在“错题复习”中再次练习");
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const retry = async () => {
    setBusy(true);
    try {
      await api.post(`/api/exercises/${r.exercise.id}/attempts`, { new: true });
      nav(`/practice/${r.exercise.id}`);
    } catch (e) {
      setMsg((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <div className="page result" data-testid="result-page">
      <div className="crumbs"><Link to="/bank">题库</Link><span>/</span>结果反馈</div>
      <h1>{r.exercise.title} <ModeTag mode={r.exercise.mode} /></h1>
      <p className="muted">第 {r.attempt.attempt_no} 次作答 · 提交于 {fmtTime(r.attempt.submitted_at)} · {r.exercise.plane_zh} · 标准答案来源：{r.label_version.source_zh}（v{r.label_version.version}，{r.label_version.review_status_zh}） · <AssistTag level={r.max_hint_level} /></p>

      <section className="score-row">
        <div className="score-main">
          <div className="score-ring" style={{ ["--p" as string]: String(Math.max(0, Math.min(1, s.dice ?? 0))) }}>
            <div className="score-ring-inner">
              <div className="score-label">总体 Dice</div>
              <div className="score-value" data-testid="dice">{fmtDice(s.dice)}</div>
              <div className="muted small">IoU {fmtDice(s.iou)}</div>
            </div>
          </div>
        </div>
        <table className="metrics">
          <tbody>
            <tr><th>我的勾画面积</th><td>{s.pred_area_mm2.toFixed(1)} {s.area_unit}</td></tr>
            <tr><th>标准面积</th><td>{s.gt_area_mm2.toFixed(1)} {s.area_unit}</td></tr>
            <tr><th>面积差异</th><td>{s.area_diff_mm2 > 0 ? "+" : ""}{s.area_diff_mm2.toFixed(1)} {s.area_unit}{s.area_diff_pct !== null && `（${s.area_diff_pct > 0 ? "+" : ""}${s.area_diff_pct.toFixed(1)}%）`}</td></tr>
            <tr><th>漏画比例</th><td>{(s.missed_fraction * 100).toFixed(0)}%（标准区域中未被覆盖的部分）</td></tr>
            <tr><th>多画比例</th><td>{(s.extra_fraction * 100).toFixed(0)}%（勾画中落在标准区域外的部分）</td></tr>
          </tbody>
        </table>
        <div className="metric-help">
          <p><strong>Dice</strong> = 2×重叠面积 ÷（我的面积 + 标准面积）；<strong>IoU</strong> = 重叠面积 ÷ 合并面积。</p>
          <p>面积按像素间距换算（每像素 {s.pixel_area_mm2.toFixed(2)} {s.area_unit}）。多张目标切片的总分先累加各切片像素再计算。</p>
          <p className="muted small">{r.metric_note}</p>
        </div>
      </section>

      <section className="panel">
        <h3>自动反馈（基于作答差异的规则）</h3>
        <ul className="feedback" data-testid="feedback">
          {r.feedback.map((f, i) => <li key={i} className={`fb-${f.level}`}><span className="rule">{f.rule}</span>{f.text}</li>)}
        </ul>
        {r.hints.length > 0 && <p className="muted small">本次使用的提示：{r.hints.map((h) => `${HINT_ZH[h.level]}${h.slice_index !== null ? `（${axisOf(r.exercise.plane)}=${h.slice_index}）` : ""}`).join("、")}</p>}
        <div className="tool-row">
          <button className={`btn ${r.exercise.mistake ? "" : "btn-primary"}`} onClick={toggleMistake} disabled={busy} data-testid="toggle-mistake">
            {r.exercise.mistake ? "移出错题本" : r.suggest_mistake ? "加入错题本（建议）" : "加入错题本"}
          </button>
          <button className="btn" onClick={retry} disabled={busy} data-testid="retry">再练一次</button>
          <Link className="btn" to={`/history?exercise=${r.exercise.id}`}>本题历史与对比</Link>
          <Link className="btn" to="/bank">返回题库</Link>
        </div>
        {msg && <p className="notice" role="status">{msg}</p>}
      </section>

      <div className="legend">
        <span><i style={{ background: rgba(COLORS.tp) }} />正确覆盖</span>
        <span><i style={{ background: rgba(COLORS.fn) }} />漏画（标准有、我没画）</span>
        <span><i style={{ background: rgba(COLORS.fp) }} />多画（我画了、标准没有）</span>
        <span><i style={{ background: COLORS.studentLine }} />我的轮廓</span>
        <span><i style={{ background: COLORS.gtLine }} />标准轮廓</span>
      </div>
      {r.slices.map((sl) => <ResultSliceCard key={sl.slice_index} r={r} sl={sl} />)}
      <Disclaimer />
    </div>
  );
}

export function ResultSliceCard({ r, sl, compact = false }: { r: AttemptResult; sl: ResultSlice; compact?: boolean }) {
  const [img, setImg] = useState<SlicePayload | null>(null);
  const [partsView, setPartsView] = useState(false);
  useEffect(() => {
    api.get<SlicePayload>(`/api/exercises/${r.exercise.id}/slices/${sl.slice_index}`).then(setImg).catch(() => setImg(null));
  }, [r.exercise.id, sl.slice_index]);
  const layers = useMemo(() => {
    const stu = b64ToBytes(sl.student_mask);
    const gt = b64ToBytes(sl.gt_mask);
    const err = b64ToBytes(sl.error_map);
    const parts = sl.gt_parts ? b64ToBytes(sl.gt_parts) : null;
    return {
      student: [{ labels: stu, fill: { 1: COLORS.student }, contours: [{ value: 1, color: COLORS.studentLine }] }] as Layer[],
      gt: (partsView && parts
        ? [{ labels: parts, fill: { 1: COLORS.anterior, 2: COLORS.posterior }, contours: [{ value: -1, color: COLORS.gtLine }] }]
        : [{ labels: gt, fill: { 1: COLORS.gt }, contours: [{ value: 1, color: COLORS.gtLine }] }]) as Layer[],
      overlay: [{ labels: err, fill: { 1: COLORS.tp, 2: COLORS.fn, 3: COLORS.fp } },
        { labels: gt, contours: [{ value: 1, color: COLORS.gtLine }] }] as Layer[],
    };
  }, [sl, partsView]);
  if (!img) return <div className="panel"><Loading /></div>;
  const ori = r.exercise.orientation;
  return (
    <section className="panel slice-card" data-testid={`result-slice-${sl.slice_index}`}>
      <div className="slice-card-head">
        <h3>目标切片 {axisOf(r.exercise.plane)} = {sl.slice_index}</h3>
        <span>Dice <strong>{fmtDice(sl.dice)}</strong> · IoU {fmtDice(sl.iou)} · 我的 {sl.pred_area_mm2.toFixed(0)} / 标准 {sl.gt_area_mm2.toFixed(0)} mm²{sl.pred_area_mm2 === 0 && " · 未勾画"}</span>
        {sl.parts && <span className="muted small">前部覆盖 {sl.parts.anterior.recall === null ? "—" : `${(sl.parts.anterior.recall * 100).toFixed(0)}%`} · 后部覆盖 {sl.parts.posterior.recall === null ? "—" : `${(sl.parts.posterior.recall * 100).toFixed(0)}%`}</span>}
        {sl.gt_parts && !compact && <label className="check"><input type="checkbox" checked={partsView} onChange={(e) => setPartsView(e.target.checked)} /> 标准掩膜按前部/后部显示</label>}
      </div>
      <div className={`quad ${compact ? "quad-compact" : ""}`}>
        {!compact && <StaticSlice image={img} orientation={ori} caption="原图" />}
        {!compact && <StaticSlice image={img} orientation={ori} layers={layers.student} caption="我的掩膜" />}
        {!compact && <StaticSlice image={img} orientation={ori} layers={layers.gt} caption={partsView ? "标准掩膜（前部 橙 / 后部 蓝）" : "标准掩膜（数据集标注）"} />}
        <StaticSlice image={img} orientation={ori} layers={layers.overlay} caption="叠加对照" testId="overlay" />
      </div>
    </section>
  );
}

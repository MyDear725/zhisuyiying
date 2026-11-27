// 学习记录：历史作答、变化趋势、同题前后对比
import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AssistTag, Empty, ErrorBox, Loading, ModeTag, fmtDice, fmtTime, useAsync } from "../components/common";
import { api, type AttemptResult, type HistoryAttempt } from "../lib/api";
import { ResultSliceCard } from "./Result";

interface Hist { attempts: HistoryAttempt[]; in_progress: { id: number; exercise_id: number; title: string; updated_at: string }[] }

export default function History() {
  const [params] = useSearchParams();
  const exFilter = params.get("exercise");
  const a = params.get("a"), b = params.get("b");
  const { data, error, loading, reload } = useAsync(() => api.get<Hist>("/api/history"), []);
  const rows = useMemo(() => (data?.attempts ?? []).filter((x) => !exFilter || String(x.exercise_id) === exFilter), [data, exFilter]);

  if (a && b) return <Compare a={a} b={b} />;
  return (
    <div className="page">
      <span className="eyebrow">Progress</span>
      <h1>学习记录{exFilter && rows[0] ? ` · ${rows[0].case_id}` : ""}</h1>
      {exFilter && <p><Link to="/history">← 查看全部记录</Link></p>}
      {loading && !data && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      {data && rows.length === 0 && <Empty title="暂无已提交的作答"><p>提交练习后，这里会显示每次作答的时间、尝试次数、提示使用情况和分数。</p><Link className="btn btn-primary" to="/bank">去练习</Link></Empty>}
      {rows.length > 0 && (
        <>
          <section className="panel">
            <h2>Dice 变化趋势</h2>
            <Trend rows={rows} />
            <p className="muted small">按提交时间排列的真实作答记录；实心点 = 自主作答，空心点 = 使用了提示。Dice 仅反映轮廓一致性。</p>
          </section>
          {exFilter && rows.length >= 2 && (
            <p><Link className="btn btn-primary" to={`/history?a=${rows[0].id}&b=${rows[rows.length - 1].id}`} data-testid="compare-first-last">对比第一次与最近一次</Link></p>
          )}
          <section className="panel">
            <h2>作答明细</h2>
            <div className="table-wrap">
              <table className="table" data-testid="history-table">
                <thead><tr><th>提交时间</th><th>题目</th><th>次数</th><th>Dice</th><th>IoU</th><th>漏画</th><th>多画</th><th>提示</th><th></th></tr></thead>
                <tbody>
                  {[...rows].reverse().map((r) => (
                    <tr key={r.id}>
                      <td>{fmtTime(r.submitted_at)}</td>
                      <td><Link to={`/history?exercise=${r.exercise_id}`}>{r.case_id}</Link> <ModeTag mode={r.mode} /></td>
                      <td>第 {r.attempt_no} 次</td>
                      <td>{fmtDice(r.dice)}</td><td>{fmtDice(r.iou)}</td>
                      <td>{(r.missed_fraction * 100).toFixed(0)}%</td><td>{(r.extra_fraction * 100).toFixed(0)}%</td>
                      <td><AssistTag level={r.max_hint_level} /></td>
                      <td><Link to={`/result/${r.id}`}>结果</Link></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
      {data && data.in_progress.length > 0 && (
        <section className="panel">
          <h2>未提交的草稿</h2>
          <ul className="list">{data.in_progress.map((p) => <li key={p.id}><Link to={`/practice/${p.exercise_id}`}>{p.title}</Link> <span className="muted">· {fmtTime(p.updated_at)}</span></li>)}</ul>
        </section>
      )}
    </div>
  );
}

function Trend({ rows }: { rows: HistoryAttempt[] }) {
  const W = 640, H = 200, P = 32;
  const n = rows.length;
  const x = (i: number) => (n === 1 ? W / 2 : P + (i * (W - 2 * P)) / (n - 1));
  const y = (d: number) => H - P - d * (H - 2 * P);
  const path = rows.map((r, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(r.dice).toFixed(1)}`).join(" ");
  return (
    <svg className="trend" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Dice 变化趋势图">
      {[0, 0.25, 0.5, 0.75, 1].map((t) => (
        <g key={t}>
          <line x1={P} x2={W - P} y1={y(t)} y2={y(t)} className="grid" />
          <text x={4} y={y(t) + 4} className="axis">{t.toFixed(2)}</text>
        </g>
      ))}
      <path d={path} className="line" />
      {rows.map((r, i) => (
        <circle key={r.id} cx={x(i)} cy={y(r.dice)} r={5} className={r.assisted ? "pt-assist" : "pt-self"}>
          <title>{`${r.case_id} 第${r.attempt_no}次：Dice ${r.dice.toFixed(2)}${r.assisted ? "（辅助）" : ""}`}</title>
        </circle>
      ))}
    </svg>
  );
}

function Compare({ a, b }: { a: string; b: string }) {
  const { data, error, loading } = useAsync(() => api.get<{ a: AttemptResult; b: AttemptResult; dice_change: number }>(`/api/compare?a=${a}&b=${b}`), [a, b]);
  if (loading) return <div className="page"><Loading /></div>;
  if (error || !data) return <div className="page"><ErrorBox error={error ?? "无法加载"} /></div>;
  const cols = [data.a, data.b];
  return (
    <div className="page" data-testid="compare-page">
      <div className="crumbs"><Link to={`/history?exercise=${data.a.exercise.id}`}>学习记录</Link><span>/</span>前后对比</div>
      <h1>{data.a.exercise.title} · 前后两次对比</h1>
      <p>Dice 变化：<strong className={data.dice_change >= 0 ? "up" : "down"}>{data.dice_change >= 0 ? "+" : ""}{data.dice_change.toFixed(2)}</strong>（{fmtDice(data.a.summary.dice)} → {fmtDice(data.b.summary.dice)}）</p>
      <div className="compare-grid">
        {cols.map((r) => (
          <div key={r.attempt.id}>
            <h3>第 {r.attempt.attempt_no} 次 · {fmtTime(r.attempt.submitted_at)} <AssistTag level={r.max_hint_level} /></h3>
            <p className="small">Dice {fmtDice(r.summary.dice)} · IoU {fmtDice(r.summary.iou)} · 漏画 {(r.summary.missed_fraction * 100).toFixed(0)}% · 多画 {(r.summary.extra_fraction * 100).toFixed(0)}%</p>
            {r.slices.map((s) => <ResultSliceCard key={s.slice_index} r={r} sl={s} compact />)}
          </div>
        ))}
      </div>
    </div>
  );
}

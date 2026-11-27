// 错题复习：错题本 + 基于真实记录的规则推荐
import { Link, useNavigate } from "react-router-dom";
import { Empty, ErrorBox, Loading, ModeTag, fmtDice, fmtTime, useAsync } from "../components/common";
import { api, type ExerciseItem, type Recommendations } from "../lib/api";

export default function Review() {
  const nav = useNavigate();
  const recs = useAsync(() => api.get<Recommendations>("/api/review/recommendations"), []);
  const mistakes = useAsync(() => api.get<ExerciseItem[]>("/api/bookmarks?kind=mistake"), []);

  const practiceAgain = async (exId: number) => {
    await api.post(`/api/exercises/${exId}/attempts`, { new: false });
    nav(`/practice/${exId}`);
  };
  const remove = async (exId: number) => {
    await api.del(`/api/bookmarks/${exId}/mistake`);
    mistakes.reload();
    recs.reload();
  };

  return (
    <div className="page">
      <span className="eyebrow">Review</span>
      <h1>错题复习</h1>
      <section className="panel">
        <h2>错题本</h2>
        {mistakes.loading && !mistakes.data && <Loading />}
        {mistakes.error && <ErrorBox error={mistakes.error} onRetry={mistakes.reload} />}
        {mistakes.data && mistakes.data.length === 0 && <Empty title="错题本为空"><p>在结果页点击“加入错题本”即可收录需要反复练习的题目。</p></Empty>}
        {mistakes.data && mistakes.data.length > 0 && (
          <table className="table" data-testid="mistake-table">
            <thead><tr><th>题目</th><th>类型</th><th>作答次数</th><th>最近 Dice</th><th>最佳 Dice</th><th>最近练习</th><th>操作</th></tr></thead>
            <tbody>
              {mistakes.data.map((e) => (
                <tr key={e.id}>
                  <td>{e.case_id}</td><td><ModeTag mode={e.mode} /></td><td>{e.submitted}</td>
                  <td>{fmtDice(e.latest_dice)}</td><td>{fmtDice(e.best_dice)}</td><td>{fmtTime(e.last_at)}</td>
                  <td className="actions">
                    <button className="btn btn-small btn-primary" onClick={() => practiceAgain(e.id)} data-testid="practice-again">再次练习</button>
                    {e.submitted >= 2 && <Link className="btn btn-small" to={`/history?exercise=${e.id}`}>前后对比</Link>}
                    <button className="btn btn-small" onClick={() => remove(e.id)}>移出</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="panel">
        <h2>推荐复习</h2>
        {recs.loading && !recs.data && <Loading />}
        {recs.error && <ErrorBox error={recs.error} onRetry={recs.reload} />}
        {recs.data && (
          <>
            <p className="muted small">推荐规则：{recs.data.rule}</p>
            {recs.data.items.length === 0 && <Empty title="暂无需要复习的题目"><p>推荐完全基于你的真实作答记录：完成练习后，低分、反复漏画或较久未复习的题目会出现在这里。</p></Empty>}
            <ul className="rec-list">
              {recs.data.items.map((r) => (
                <li key={r.exercise.id}>
                  <div><strong>{r.exercise.case_id}</strong> <ModeTag mode={r.exercise.mode} /> <span className="muted">最近 Dice {fmtDice(r.latest_dice)} · 共 {r.attempts} 次</span></div>
                  <div className="reasons">推荐理由：{r.reasons.join("；")}</div>
                  <button className="btn btn-small" onClick={() => practiceAgain(r.exercise.id)}>去练习</button>
                </li>
              ))}
            </ul>
            {recs.data.new_suggestions.length > 0 && (
              <>
                <h3>新题建议</h3>
                <ul className="list">{recs.data.new_suggestions.map((r) => <li key={r.exercise.id}><Link to={`/practice/${r.exercise.id}`}>{r.exercise.case_id}</Link> <span className="muted">· {r.reasons.join("；")}</span></li>)}</ul>
              </>
            )}
          </>
        )}
      </section>
    </div>
  );
}

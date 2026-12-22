import { ArchiveImage } from "../components/ArchiveImage";
import { useState, type MouseEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Empty, ErrorBox, Loading, ModeTag, fmtDice, useAsync } from "../components/common";
import { api, type ExerciseItem } from "../lib/api";
import { DatasetChips } from "./Reference";
import PillNav, { type PillNavProps } from "../components/PillNav";

const PILL_STYLE: Partial<PillNavProps> = {
  theme: "light", layout: "joined", itemStyle: "pill", hoverEffect: "fill", indicator: "pill",
  surface: "solid", size: "sm", collapse: "never", intro: false,
  highlightColor: "#89634e", highlightTextColor: "#fffaf3", barColor: "#e9e0d5", textColor: "#625346",
  style: {
    "--pn-inner": "40px", "--pn-h": "46px",
    "--pn-tile": "linear-gradient(180deg, #fcf8f1 0%, #f2eade 100%)",
    "--pn-tile-rim": "inset 0 0 0 1px rgba(126,96,70,0.10), inset 0 1px 0 #fffaf3, 0 2px 5px -3px rgba(99,73,51,0.22)",
    "--pn-shadow": "0 2px 8px -4px rgba(99,73,51,0.16)",
    "--pn-edge": "rgba(126,96,70,0.12)", "--pn-rim": "rgba(255,250,243,0.8)",
    "--pn-ring": "#89634e",
  },
};
const MODES = [["practice", "练习题"], ["exam", "测验题"]] as const;

const FILTERS = [
  ["all", "全部"], ["todo", "未完成"], ["done", "已完成"], ["favorite", "已收藏"], ["mistake", "错题"],
] as const;
const STATE_ZH = { not_started: "未开始", in_progress: "进行中", done: "已完成" };

export default function Bank() {
  const [params, setParams] = useSearchParams();
  const filter = params.get("filter") ?? "all";
  const mode = params.get("mode") ?? "practice";
  const dataset = params.get("dataset");
  const { data, error, loading, reload, setData } = useAsync(
    () => api.get<ExerciseItem[]>(`/api/exercises?filter=${filter}&mode=${mode}${dataset ? `&dataset=${encodeURIComponent(dataset)}` : ""}`), [filter, mode, dataset]);
  const [busyId, setBusyId] = useState<number | null>(null);

  const set = (k: string, v: string | null) => { const p = new URLSearchParams(params); if (v === null) p.delete(k); else p.set(k, v); setParams(p, { replace: true }); };
  const hrefFor = (key: string, value: string) => { const p = new URLSearchParams(params); p.set(key, value); return `/bank?${p}`; };
  const selectParam = (key: string, value: string, event: MouseEvent<HTMLElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    set(key, value);
  };
  const toggleFav = async (e: ExerciseItem) => {
    setBusyId(e.id);
    try {
      if (e.favorite) await api.del(`/api/bookmarks/${e.id}/favorite`);
      else await api.put(`/api/bookmarks/${e.id}/favorite`);
      setData((data ?? []).map((x) => (x.id === e.id ? { ...x, favorite: !x.favorite } : x)).filter((x) => filter !== "favorite" || x.favorite));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="page bank">
      <span className="eyebrow">{mode === "exam" ? "Assessment" : "Practice library"}</span>
      <h1>{mode === "exam" ? "测验题库" : "练习题库"}</h1>
      <p className="muted">每道题目对应数据集中的一个真实影像，需要在若干张 ★ 目标切片上勾画指定结构（如海马题目：在 3 张矢状面切片上<strong>勾画整个海马</strong>，即数据集“前部”+“后部”标签合并）。练习可使用分级提示；测验不提供提示，用于独立评估。</p>
      <DatasetChips value={dataset} onChange={(id) => set("dataset", id)} />
      <div className="filter-bar">
        <PillNav
          {...PILL_STYLE}
          className="bank-pill-nav"
          ariaLabel="题目类型"
          items={MODES.map(([key, label]) => ({ label, href: hrefFor("mode", key) }))}
          activeHref={hrefFor("mode", mode)}
          onItemClick={(_, index, event) => selectParam("mode", MODES[index][0], event)}
        />
        <PillNav
          {...PILL_STYLE}
          className="bank-pill-nav"
          ariaLabel="筛选"
          items={FILTERS.map(([key, label]) => ({ label, href: hrefFor("filter", key) }))}
          activeHref={hrefFor("filter", filter)}
          onItemClick={(_, index, event) => selectParam("filter", FILTERS[index][0], event)}
        />
      </div>
      {loading && !data && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      {data && data.length === 0 && <Empty title="没有符合条件的题目">{filter !== "all" && <button className="btn" onClick={() => set("filter", "all")}>查看全部</button>}</Empty>}
      <div className="card-grid" data-testid="exercise-grid">
        {data?.map((e) => (
          <article key={e.id} className="ex-card" data-testid="exercise-card">
            <Link to={`/practice/${e.id}`} className="ex-thumb" aria-label={`打开 ${e.title}`}>
              <ArchiveImage src={`/api/thumbs/${e.case_id}/${e.thumb_slice}.png`} alt={`${e.case_id} ${e.plane_zh}缩略图（仅影像，无标注）`} loading="lazy" />
            </Link>
            <div className="ex-body">
              <div className="ex-title"><Link to={`/practice/${e.id}`} title={e.case_id}>{e.case_id}</Link> <ModeTag mode={e.mode} /></div>
              <div className="muted ex-details" title={`${e.plane_zh} · 目标：${e.target_name} · ${e.n_targets} 张目标切片`}>{e.plane_zh} · 目标：{e.target_name} · {e.n_targets} 张目标切片</div>
              <div className="ex-state">
                <span className={`state-dot st-${e.state}`}>{STATE_ZH[e.state]}</span>
                {e.submitted > 0 && <span className="small">最近 {fmtDice(e.latest_dice)} · 最佳 {fmtDice(e.best_dice)} · {e.submitted} 次</span>}
                {e.mistake && <span className="tag tag-warn">错题</span>}
              </div>
            </div>
            <button className={`fav ${e.favorite ? "on" : ""}`} onClick={() => toggleFav(e)} disabled={busyId === e.id} aria-label={e.favorite ? "取消收藏" : "收藏"} title={e.favorite ? "取消收藏" : "收藏"}>{e.favorite ? "★" : "☆"}</button>
          </article>
        ))}
      </div>
    </div>
  );
}

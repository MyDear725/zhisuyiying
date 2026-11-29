// 学习参考库：可查看影像与标准轮廓（仅限参考分组病例）
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import CardSwap, { type CardSwapItem } from "../components/CardSwap";
import Folder, { type FolderItem } from "../components/Folder";
import { StaticSlice, type Layer } from "../components/StaticSlice";
import { ErrorBox, Loading, useAsync } from "../components/common";
import { api, type DatasetsResponse, type RefHit, type RetrievalMethod, type SlicePayload } from "../lib/api";
import { renderArt } from "../lib/art";
import { b64ToBytes } from "../lib/mask";
import { COLORS, rgba } from "../lib/render";

interface RefCase { case_id: string; thumb_slice: number; n_qualifying: number; shape: number[]; dataset_id: string; dataset_name: string; target_name: string }
interface RefCaseDetail {
  case_id: string; plane_zh: string; n_slices: number; height: number; width: number; spacing_mm: [number, number];
  slices: { slice_index: number; fg_area_px: number; anterior_px: number; posterior_px: number; qualifies: number }[];
  label_names: Record<string, string>; label_source: string;
  dataset_id: string; dataset_name: string; target_name: string; has_parts: boolean;
}

export default function Reference() {
  const { caseId } = useParams();
  return caseId ? <RefCaseView caseId={caseId} /> : <RefList />;
}

export function DatasetChips({ value, onChange, testId = "dataset-chips" }: { value: string | null; onChange: (id: string | null) => void; testId?: string }) {
  const ds = useAsync(() => api.get<DatasetsResponse>("/api/datasets"), []);
  const installed = (ds.data?.datasets ?? []).filter((d) => d.status === "installed");
  if (installed.length < 2) return null;
  return (
    <div className="seg dataset-seg" role="tablist" aria-label="数据集" data-testid={testId}>
      <button className={value === null ? "on" : ""} onClick={() => onChange(null)} role="tab" aria-selected={value === null}>全部部位</button>
      {installed.map((d) => (
        <button key={d.id} className={value === d.id ? "on" : ""} onClick={() => onChange(d.id)} role="tab" aria-selected={value === d.id}>
          <i className="dot" style={{ background: d.accent }} />{d.organ}
        </button>
      ))}
    </div>
  );
}

function RefList() {
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const dataset = params.get("dataset");
  const { data, error, loading, reload } = useAsync(
    () => api.get<RefCase[]>(`/api/reference/cases${dataset ? `?dataset=${encodeURIComponent(dataset)}` : ""}`), [dataset]);
  const [q, setQ] = useState("");
  const [deck, setDeck] = useState<CardSwapItem[]>([]);
  const [deckIds, setDeckIds] = useState<string[]>([]);
  const list = (data ?? []).filter((c) => c.case_id.includes(q.trim()));

  // 精选卡片：按含目标结构的切片数从多到少等间隔挑 5 个病例，渲染真实切片与标准轮廓
  useEffect(() => {
    if (!data || data.length === 0) { setDeck([]); return; }
    let alive = true;
    const sorted = [...data].sort((a, b) => b.n_qualifying - a.n_qualifying || a.case_id.localeCompare(b.case_id));
    const step = Math.max(1, Math.floor(sorted.length / 5));
    const picks = Array.from(new Set([0, 1, 2, 3, 4].map((i) => sorted[Math.min(sorted.length - 1, i * step)])));
    Promise.all(picks.map((c) => api.get<SlicePayload>(`/api/reference/cases/${c.case_id}/slices/${c.thumb_slice}`))).then((sl) => {
      if (!alive) return;
      const accents = ["#E07A5F", "#81B29A", "#8E9AAF", "#F2CC8F", "#B5838D"];
      setDeck(sl.map((s, i) => ({
        title: picks[i].case_id,
        subtitle: `${picks[i].dataset_name} · ${picks[i].n_qualifying} 张含${picks[i].target_name}的切片`,
        meta: "点击打开 · 拖动换下一张",
        accent: accents[i % accents.length],
        image: renderArt(s, { style: picks[i].dataset_id === "msd_task04_hippocampus" ? "parts" : "tint", accent: [224, 122, 95], width: 560, height: 380, zoom: 1.08 }),
      })));
      setDeckIds(picks.map((p) => p.case_id));
    }).catch(() => undefined);
    return () => { alive = false; };
  }, [data]);

  const setDataset = (id: string | null) => { const p = new URLSearchParams(params); if (id) p.set("dataset", id); else p.delete("dataset"); setParams(p, { replace: true }); };

  return (
    <div className="page">
      <section className="ref-hero">
        <div className="ref-hero-copy">
          <span className="eyebrow">Reference atlas</span>
          <h1>学习参考库</h1>
          <p className="muted">参考库中的病例<strong>允许查看标准轮廓</strong>（具体来源以数据集说明为准；OASIS本地衍生标签来源待核实）。参考库与练习题库、独立评估集按影像文件分开，不包含任何练习/测验题目的答案。</p>
          <DatasetChips value={dataset} onChange={setDataset} />
          <p className="muted small">右侧卡片每 4 秒轮换一次，可拖动最前面的卡片换下一张，点击打开病例。</p>
        </div>
        <div className="ref-hero-deck">
          {deck.length > 0 && (
            <CardSwap
              items={deck}
              width={360}
              height={250}
              cardDistance={46}
              verticalDistance={52}
              depth={90}
              skewAmount={4}
              visibleCards={4}
              cardRadius={18}
              delay={4000}
              speed={1}
              bounce={0.35}
              parallax={0.5}
              hoverSpread={0.12}
              dim={0.5}
              autoplay
              pauseOnHover
              draggable
              onCardClick={(i) => nav(`/reference/${deckIds[i]}`)}
              aria-label="精选参考病例"
            />
          )}
        </div>
      </section>
      <input className="search" placeholder="按病例编号筛选，如 012" value={q} onChange={(e) => setQ(e.target.value)} aria-label="筛选病例" />
      {loading && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      <div className="card-grid small-cards">
        {list.map((c) => (
          <Link key={c.case_id} to={`/reference/${c.case_id}`} className="ex-card ref-list-card">
            <div className="ex-thumb"><img src={`/api/thumbs/${c.case_id}/${c.thumb_slice}.png`} alt={`${c.case_id} 缩略图`} loading="lazy" /></div>
            <div className="ex-body"><div className="ex-title">{c.case_id}</div><div className="muted small">{c.n_qualifying} 张含{c.target_name}切片</div></div>
          </Link>
        ))}
      </div>
    </div>
  );
}

function RefCaseView({ caseId }: { caseId: string }) {
  const det = useAsync(() => api.get<RefCaseDetail>(`/api/reference/cases/${caseId}`), [caseId]);
  const [idx, setIdx] = useState<number | null>(null);
  const [img, setImg] = useState<SlicePayload | null>(null);
  const [view, setView] = useState<"parts" | "whole" | "none">("parts");
  const [sim, setSim] = useState<{ method: RetrievalMethod; results: RefHit[] } | null>(null);
  const [simImgs, setSimImgs] = useState<Record<string, SlicePayload>>({});
  const [papers, setPapers] = useState<(FolderItem & { slice: number | null })[]>([]);
  useEffect(() => { setIdx(null); setImg(null); setPapers([]); }, [caseId]);

  // 病例档案：挑 3 张代表性切片（面积最大，彼此相隔）+ 一页病例信息
  useEffect(() => {
    const d = det.data;
    if (!d) return;
    let alive = true;
    const byArea = [...d.slices].filter((x) => x.fg_area_px > 0).sort((a, b) => b.fg_area_px - a.fg_area_px);
    const keys: number[] = [];
    for (const x of byArea) {
      if (keys.every((k) => Math.abs(k - x.slice_index) >= 3)) keys.push(x.slice_index);
      if (keys.length === 3) break;
    }
    keys.sort((a, b) => a - b);
    Promise.all(keys.map((k) => api.get<SlicePayload>(`/api/reference/cases/${caseId}/slices/${k}`))).then((sl) => {
      if (!alive) return;
      const info: FolderItem & { slice: number | null } = {
        title: "病例信息", slice: null,
        content: (
          <div className="paper-sheet">
            <b>{d.case_id}</b>
            <span>{d.dataset_name}</span>
            <span>{d.plane_zh} · 共 {d.n_slices} 张</span>
            <span>切片 {d.height}×{d.width} 像素</span>
            <span>像素间距 {d.spacing_mm.map((v) => v.toFixed(2)).join(" × ")} mm</span>
            <span>标注：{d.label_source}</span>
          </div>
        ),
        subtitle: `${d.dataset_name} · ${d.plane_zh} · 共 ${d.n_slices} 张 · 标注：${d.label_source}`,
      };
      setPapers([info, ...sl.map((s, i) => ({
        title: `第 ${keys[i]} 张`, slice: keys[i], actionLabel: "在查看器中打开",
        subtitle: `${d.target_name}面积 ${d.slices[keys[i]].fg_area_px} 像素`,
        image: renderArt(s, { style: d.has_parts ? "parts" : "tint", accent: [224, 122, 95], width: 420, height: 300, zoom: 1.05 }),
      }))]);
    }).catch(() => undefined);
    return () => { alive = false; };
  }, [det.data, caseId]);

  useEffect(() => {
    if (det.data && idx === null) {
      const best = [...det.data.slices].sort((a, b) => b.fg_area_px - a.fg_area_px)[0];
      setIdx(best.slice_index);
    }
  }, [det.data, idx]);
  useEffect(() => {
    if (idx === null) return;
    api.get<SlicePayload>(`/api/reference/cases/${caseId}/slices/${idx}`).then(setImg);
    setSim(null);
  }, [caseId, idx]);

  const layers = useMemo<Layer[]>(() => {
    if (!img?.labels || view === "none") return [];
    const lab = b64ToBytes(img.labels);
    return view === "parts" && det.data?.has_parts !== false
      ? [{ labels: lab, fill: { 1: COLORS.anterior, 2: COLORS.posterior }, contours: [{ value: -1, color: COLORS.gtLine }] }]
      : [{ labels: lab, fill: { 1: COLORS.gt, 2: COLORS.gt }, contours: [{ value: -1, color: COLORS.gtLine }] }];
  }, [img, view, det.data]);

  const findSimilar = async () => {
    if (idx === null) return;
    const r = await api.get<{ method: RetrievalMethod; results: RefHit[] }>(`/api/reference/cases/${caseId}/slices/${idx}/similar?k=4`);
    setSim(r);
    const imgs: Record<string, SlicePayload> = {};
    await Promise.all(r.results.map(async (h) => {
      imgs[`${h.case_id}-${h.slice_index}`] = await api.get<SlicePayload>(`/api/reference/cases/${h.case_id}/slices/${h.slice_index}`);
    }));
    setSimImgs(imgs);
  };

  if (det.error) return <div className="page"><ErrorBox error={det.error} /></div>;
  if (!det.data || idx === null) return <div className="page"><Loading /></div>;
  const d = det.data;
  const cur = d.slices[idx];
  return (
    <div className="page">
      <div className="crumbs"><Link to="/reference">学习参考库</Link><span>/</span>{caseId}</div>
      <h1>参考病例 {caseId} <span className="tag tag-ref">参考病例 · 可看标准轮廓</span></h1>
      <p className="muted small">{d.dataset_name} · 目标：{d.target_name}</p>
      <div className="ref-layout">
        <div>
          <StaticSlice image={img ?? { ...placeholder(d) }} orientation={img?.orientation} layers={layers}
            caption={`${d.plane_zh} 第 ${idx} 张（共 ${d.n_slices} 张）`} testId="ref-slice" />
          <div className="slice-nav">
            <button className="btn btn-icon" onClick={() => setIdx(Math.max(0, idx - 1))} aria-label="上一张">‹</button>
            <input type="range" min={0} max={d.n_slices - 1} value={idx} onChange={(e) => setIdx(Number(e.target.value))} aria-label="切片位置" />
            <button className="btn btn-icon" onClick={() => setIdx(Math.min(d.n_slices - 1, idx + 1))} aria-label="下一张">›</button>
          </div>
        </div>
        <div className="ref-side">
        {papers.length > 0 && (
          <div className="panel folder-panel">
            <h3>病例档案</h3>
            <Folder
              label={`病例档案 · ${caseId}`}
              items={papers}
              onItemClick={(it) => { const p = it as FolderItem & { slice: number | null }; if (p.slice !== null) setIdx(p.slice); }}
              mode="flap"
              variant="solid"
              layout="spread"
              color="#8E9AAF"
              paperColor="#FBF8F3"
              tabPosition="right"
              openOn="click"
              size={1.1}
              frost={0.25}
              tilt={0.5}
              speed={1}
              bounce={0.4}
              peek
              intro
              draggable
              zoomOnClick
              theme="light"
            />
          </div>
        )}
        <div className="panel">
          <h3>标签说明</h3>
          <div className="seg">
            {d.has_parts && <button className={view === "parts" ? "on" : ""} onClick={() => setView("parts")}>{d.label_names["1"]?.split(" ")[0]} / {d.label_names["2"]?.split(" ")[0]}</button>}
            <button className={view === "whole" || (!d.has_parts && view === "parts") ? "on" : ""} onClick={() => setView("whole")}>{d.target_name}</button>
            <button className={view === "none" ? "on" : ""} onClick={() => setView("none")}>隐藏</button>
          </div>
          <div className="legend">
            {d.has_parts
              ? <><span><i style={{ background: rgba(COLORS.anterior) }} />{d.label_names["1"]}</span><span><i style={{ background: rgba(COLORS.posterior) }} />{d.label_names["2"]}</span></>
              : <span><i style={{ background: rgba(COLORS.gt) }} />{d.target_name}</span>}
          </div>
          {d.has_parts
            ? <p className="small">本切片：{d.label_names["1"]} {cur.anterior_px} 像素、{d.label_names["2"]} {cur.posterior_px} 像素{cur.qualifies ? "（满足题库筛选规则）" : ""}。标注来源：{d.label_source}。</p>
            : <p className="small">本切片：{d.target_name} {cur.fg_area_px} 像素{cur.qualifies ? "（满足题库筛选规则）" : ""}。标注来源：{d.label_source}。</p>}
          {d.has_parts && <p className="muted small">据数据集论文，“前部”对应海马头部，“后部”为体部与尾部之和。方位字母由影像仿射矩阵推导；影像为局部裁剪，无法判断是左侧还是右侧海马。</p>}
          <button className="btn" onClick={findSimilar}>查找相似参考切片</button>
          {sim && (
            <div className="ref-block">
              <p className="muted small">{sim.method.description} {sim.method.score_note}</p>
              <div className="ref-grid">
                {sim.results.map((h) => {
                  const im = simImgs[`${h.case_id}-${h.slice_index}`];
                  return (
                    <Link key={h.case_id} to={`/reference/${h.case_id}`} className="ref-card" onClick={() => setIdx(null)}>
                      {im && <StaticSlice image={im} />}
                      <div className="ref-meta"><span>#{h.rank} {h.case_id} · 第 {h.slice_index} 张</span><span>余弦 {h.cosine.toFixed(3)}</span></div>
                    </Link>
                  );
                })}
              </div>
            </div>
          )}
        </div>
        </div>
      </div>
    </div>
  );
}

function placeholder(d: RefCaseDetail): SlicePayload {
  return {
    case_id: d.case_id, plane: "sagittal", slice_index: 0, height: d.height, width: d.width,
    data: new Array(d.height * d.width).fill(0), p_low: 0, p_high: 1, vmin: 0, vmax: 1, spacing_mm: [1, 1],
    orientation: { top: { letter: "", zh: "" }, bottom: { letter: "", zh: "" }, left: { letter: "", zh: "" }, right: { letter: "", zh: "" } },
  };
}

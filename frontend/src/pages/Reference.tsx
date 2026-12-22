import { ArchiveImage } from "../components/ArchiveImage";
// 学习参考库：可查看影像与标准轮廓（仅限参考分组病例）
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import CardSwap, { type CardSwapItem } from "../components/CardSwap";
import Folder, { type FolderItem } from "../components/Folder";
import { StaticSlice } from "../components/StaticSlice";
import { ErrorBox, Loading, useAsync } from "../components/common";
import { api, type DatasetsResponse, type Orientation, type RefHit, type RetrievalMethod, type SlicePayload } from "../lib/api";
import { renderArt } from "../lib/art";
import { b64ToBytes } from "../lib/mask";
import { COLORS, rgba } from "../lib/render";
import { PrivateArchive, PrivateSampleCard, useArchiveCovers, type LoadSampleCover } from "../components/PrivateArchive";
import { VolumeViewer, type VolumeFrame, type VolumePlane } from "../components/VolumeViewer";
import { labelColor, unpackLabelLayers } from "../lib/volumeLabels";

import { archiveUrl, bodyRegions, importUrl, listResourceDatasets, loadPrivateDataset, statusName, type PrivateDataset, type PrivateDatasetDetail, type PrivateSample } from "../lib/privateDatasets";

interface RefCase { case_id: string; thumb_slice: number; n_qualifying: number; shape: number[]; dataset_id: string; dataset_name: string; target_name: string }
interface RefCaseDetail {
  case_id: string; plane: VolumePlane; plane_zh: string; n_slices: number; height: number; width: number; spacing_mm: [number, number];
  slices: { slice_index: number; fg_area_px: number; anterior_px: number; posterior_px: number; qualifies: number }[];
  label_names: Record<string, string>; label_source: string;
  dataset_id: string; dataset_name: string; target_name: string; has_parts: boolean;
}

export default function Reference() {
  const { caseId } = useParams();
  const [params] = useSearchParams();
  const legacyDataset = params.get("private");
  if (legacyDataset) {
    const canonical = new URLSearchParams(params);
    canonical.delete("private");
    canonical.set("dataset", legacyDataset);
    return <Navigate replace to={{ search: canonical.toString() }} />;
  }
  const dataset = params.get("dataset");
  const slice = params.get("slice");
  if (caseId && dataset) return <ScopedCase key={dataset + "/" + caseId} dataset={dataset} caseId={caseId} slice={slice} />;
  return caseId ? <RefCaseView key={caseId + "/" + slice} caseId={caseId} requestedSlice={slice} /> : <RefList />;
}

function ScopedCase({ dataset, caseId, slice }: { dataset: string; caseId: string; slice: string | null }) {
  const requestedArchive = dataset.startsWith("private_");
  const catalog = useAsync(() => listResourceDatasets(requestedArchive), [requestedArchive]);
  if (catalog.error) return <div className="page"><ErrorBox error={catalog.error} onRetry={catalog.reload} /></div>;
  if (!catalog.data) return <div className="page"><Loading /></div>;
  if (catalog.data.datasets.some(d => d.task_id === dataset) || requestedArchive)
    return <PrivateArchive taskId={dataset} caseId={caseId} />;
  return <RefCaseView key={caseId + "/" + slice} caseId={caseId} requestedSlice={slice} />;
}

export function DatasetChips({ value, onChange, testId = "dataset-chips", imports = [] }: {
  value: string | null; onChange: (id: string | null) => void; testId?: string; imports?: PrivateDataset[];
}) {
  const catalog = useAsync(() => api.get<DatasetsResponse>("/api/datasets"), []);
  const choices = (catalog.data?.datasets ?? []).filter(d => d.status === "installed")
    .map(d => ({ id: d.id, title: d.organ, accent: d.accent }));
  choices.push(...imports.map(d => ({ id: d.task_id, title: d.name, accent: "#81B29A" })));
  if (choices.length < 2 && !imports.length) return null;
  return <div className="seg dataset-seg" role="tablist" aria-label="数据集" data-testid={testId}>
    <button className={value === null ? "on" : ""} onClick={() => onChange(null)} role="tab" aria-selected={value === null}>全部部位</button>
    {choices.map(d => <button key={d.id} className={value === d.id ? "on" : ""} onClick={() => onChange(d.id)} role="tab" aria-selected={value === d.id}>
      <i className="dot" style={{ background: d.accent }} />{d.title}
    </button>)}
  </div>;
}

type CaseEntry = { kind: "public"; record: RefCase } | { kind: "imported"; dataset: PrivateDataset; sample: PrivateSample };
const caseTitle = (entry: CaseEntry) => entry.kind === "public" ? entry.record.case_id : entry.sample.name;
const caseHref = (entry: CaseEntry) => entry.kind === "public"
  ? "/reference/" + encodeURIComponent(entry.record.case_id) : archiveUrl(entry.dataset.task_id, entry.sample.case_id);
const publicThumb = (record: RefCase) => `/api/thumbs/${encodeURIComponent(record.case_id)}/${record.thumb_slice}.png`;

function interleave(groups: CaseEntry[][]) {
  // 每个数据集先展示一个病例，使“全部部位”的首屏能直接进入不同来源的档案。
  const entries: CaseEntry[] = [];
  const longest = Math.max(0, ...groups.map(group => group.length));
  for (let i = 0; i < longest; i++) {
    for (const group of groups) if (i < group.length) entries.push(group[i]);
  }
  return entries;
}

function representative<T,>(items: T[], count: number) {
  const step = Math.max(1, Math.floor(items.length / count));
  return Array.from({ length: Math.min(items.length, count) }, (_, index) => items[index * step]);
}

function useFeaturedImages(featured: CaseEntry[], loadCover: LoadSampleCover) {
  const [images, setImages] = useState<Record<string, string | null>>({});
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      // 本机影像按张读取，避免打开档案时同时解压多个大体积 NIfTI。
      for (const entry of featured) {
        if (controller.signal.aborted) return;
        let image: string | null = null;
        try {
          if (entry.kind === "imported") {
            image = await loadCover({ ...entry.dataset, cover_case_id: entry.sample.case_id }, controller.signal);
          } else {
            const c = entry.record;
            const s = await api.get<SlicePayload>(`/api/reference/cases/${encodeURIComponent(c.case_id)}/slices/${c.thumb_slice}`, controller.signal);
            image = renderArt(s, { style: c.dataset_id === "msd_task04_hippocampus" ? "parts" : "tint", accent: [224, 122, 95], width: 560, height: 380, zoom: 1.08 });
          }
        } catch {
          if (entry.kind === "public") image = publicThumb(entry.record);
        }
        if (!controller.signal.aborted) setImages(previous => ({ ...previous, [caseHref(entry)]: image }));
      }
    }
    void load();
    return () => controller.abort();
  }, [featured, loadCover]);
  return images;
}

type StatusFilter = "all" | PrivateSample["status"];
const PAGE_SIZE = 12;

function RefList() {
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const dataset = params.get("dataset");
  const requestedArchive = !!dataset?.startsWith("private_");
  const resources = useAsync(() => listResourceDatasets(requestedArchive), [requestedArchive]);
  const references = useAsync(() => api.get<RefCase[]>("/api/reference/cases"), []);
  const imports = useMemo(() => (resources.data?.datasets ?? []).filter(d => !dataset || d.task_id === dataset)
    .sort((a, b) => b.sample_count - a.sample_count), [resources.data, dataset]);
  const details = useAsync(async () => {
    const results = await Promise.allSettled(imports.filter(d => d.sample_count > 0).map(d => loadPrivateDataset(d.task_id)));
    const loaded: PrivateDatasetDetail[] = [];
    const errors: string[] = [];
    for (const r of results) {
      if (r.status === "fulfilled") loaded.push(r.value);
      else errors.push(r.reason instanceof Error ? r.reason.message : String(r.reason));
    }
    return { loaded, errors, imports };
  }, [imports]);
  const groups = useMemo(() => {
    const publicRows = (references.data ?? []).filter(c => !dataset || c.dataset_id === dataset)
      .map(record => ({ kind: "public" as const, record }));
    const imported = details.data?.imports === imports ? details.data.loaded : [];
    const localGroups = imported.map(d => d.cases.map((sample): CaseEntry => ({ kind: "imported", dataset: d, sample })));
    return { publicRows, localGroups };
  }, [references.data, details.data, imports, dataset]);
  const entries = useMemo(() => interleave([groups.publicRows, ...groups.localGroups]), [groups]);
  const featured = useMemo(() => {
    const sorted = [...groups.publicRows].sort((a, b) =>
      b.record.n_qualifying - a.record.n_qualifying || a.record.case_id.localeCompare(b.record.case_id));
    const publicPicks = representative(sorted, 5);
    const localPicks = interleave(groups.localGroups.map(group => representative(group, 3)));
    return [...publicPicks.slice(0, 2), ...localPicks.slice(0, 3), ...publicPicks.slice(2)].slice(0, 5);
  }, [groups]);
  const loadCover = useArchiveCovers();
  const images = useFeaturedImages(featured, loadCover);
  const accents = ["#E07A5F", "#81B29A", "#8E9AAF", "#F2CC8F", "#B5838D"];
  const deck: CardSwapItem[] = featured.map((entry, i) => ({
    title: caseTitle(entry),
    image: images[caseHref(entry)] ?? (entry.kind === "public" ? publicThumb(entry.record) : undefined),
    subtitle: entry.kind === "public" ? `${entry.record.dataset_name} · ${entry.record.n_qualifying} 张含${entry.record.target_name}的切片`
      : `${entry.dataset.name} · ${statusName[entry.sample.status]}`,
    meta: "点击打开病例", accent: accents[i],
  }));
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const setDataset = (id: string | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set("dataset", id); else next.delete("dataset");
    setParams(next, { replace: true });
    setStatus("all"); setLimit(PAGE_SIZE);
  };
  const query = q.trim().toLocaleLowerCase();
  const matches = entries.filter(entry => {
    if (status !== "all" && (entry.kind !== "imported" || entry.sample.status !== status)) return false;
    const fields = entry.kind === "public" ? [entry.record.case_id, entry.record.dataset_name, entry.record.target_name]
      : [entry.sample.name, entry.sample.case_id, entry.dataset.name, entry.dataset.series];
    return !query || fields.some(value => value.toLocaleLowerCase().includes(query));
  });
  const selected = dataset ? imports[0] : undefined;
  const localCount = imports.reduce((n, d) => n + d.sample_count, 0);
  const complete = imports.reduce((n, d) => n + d.completed_count, 0);
  const inProgress = imports.reduce((n, d) => n + d.in_progress_count, 0);
  const filters: { id: StatusFilter; text: string; count: number }[] = [
    { id: "all", text: "全部病例", count: localCount + groups.publicRows.length },
    { id: "completed", text: "已完成", count: complete },
    { id: "in_progress", text: "进行中", count: inProgress },
    { id: "unstarted", text: "待标注", count: localCount - complete - inProgress },
  ];
  const loading = resources.loading || (!selected && references.loading) || (imports.length > 0 && (details.loading || details.data?.imports !== imports));
  const loadErrors = details.data?.imports === imports ? details.data.errors : [];

  return <div className="page ref-library">
    <section className="ref-hero">
      <div className="ref-hero-copy">
        <span className="eyebrow">Reference atlas</span>
        <h1>学习参考库</h1>
        <p className="muted">{selected ? "浏览样本的原始影像、配对参考标签与标注版本，或在三视图中继续标注。" : "教学参考病例可查看配套轮廓，与练习及评估集按影像文件分开。OASIS 本地衍生标签的来源待核实。导入病例可查看原始影像、配对参考标签和标注进度。"}</p>
        <DatasetChips value={dataset} imports={resources.data?.datasets} onChange={setDataset} />
        {deck.length > 1 && <p className="muted small">精选档案每 4 秒轮换一次，拖动可换下一张，点击可打开病例。</p>}
      </div>
      <div className="ref-hero-deck">{deck.length > 0 && <CardSwap
        key={dataset ?? "all"} items={deck} width={360} height={250} cardDistance={46} verticalDistance={52} depth={90}
        skewAmount={4} visibleCards={4} cardRadius={18} delay={4000} speed={1} bounce={0.35} parallax={0.5}
        hoverSpread={0.12} dim={0.5} autoplay pauseOnHover draggable aria-label="精选参考病例"
        onCardClick={i => { const entry = featured[i]; if (entry) nav(caseHref(entry)); }} />}</div>
    </section>
    <section aria-label="病例档案">
      <header className="ref-collection-head">
        <div><h2>{selected?.name ?? "病例档案"}</h2>
          {selected && <p className="muted small">{bodyRegions[selected.region]} · {selected.series} · {selected.sample_count} 个样本</p>}
          {imports.length > 0 && <div className="ref-progress">
            <span>{selected ? "标注进度" : "导入样本标注进度"} · 已完成 {complete} / {localCount}</span>
            <progress value={complete} max={Math.max(localCount, 1)} aria-label="样本标注完成进度" />
          </div>}
        </div>
        <Link className="btn btn-small" to={importUrl(selected?.task_id)}>{selected ? "追加样本" : "导入数据集"}</Link>
      </header>
      <div className="ref-collection-filters">
        <input className="search" type="search" placeholder="搜索病例编号、样本名或数据集" value={q} aria-label="筛选病例"
          onChange={e => { setQ(e.target.value); setLimit(PAGE_SIZE); }} />
        {imports.length > 0 && <div className="seg" role="group" aria-label="筛选标注状态">
          {filters.map(f => <button key={f.id} aria-pressed={status === f.id} className={status === f.id ? "on" : ""}
            onClick={() => { setStatus(f.id); setLimit(PAGE_SIZE); }}>{f.text} {f.count}</button>)}
        </div>}
      </div>
      {resources.error && <ErrorBox error={resources.error} onRetry={resources.reload} />}
      {!selected && references.error && <ErrorBox error={references.error} onRetry={references.reload} />}
      {loadErrors.length > 0 && <ErrorBox error={loadErrors.join(" · ")} onRetry={details.reload} />}
      {loading && <Loading />}
      <div className="card-grid small-cards">
        {matches.slice(0, limit).map(entry => {
          const href = caseHref(entry);
          if (entry.kind === "imported") return <PrivateSampleCard key={href} dataset={entry.dataset} sample={entry.sample} showDataset={!selected} loadCover={loadCover}
            featuredCover={featured.includes(entry) ? (href in images ? images[href] : "") : undefined} />;
          const c = entry.record;
          return <Link key={href} to={href} className="ex-card ref-list-card">
            <div className="ex-thumb"><ArchiveImage src={publicThumb(c)} alt={c.case_id + " 缩略图"} loading="lazy" /></div>
            <div className="ex-body"><div className="ex-title">{c.case_id}</div>
              {!dataset && <span className="ref-card-source">{c.dataset_name}</span>}
              <span className="muted small">{c.n_qualifying} 张含{c.target_name}切片</span></div>
          </Link>;
        })}
      </div>
      {matches.length > limit && <button className="btn ref-show-more" onClick={() => setLimit(n => n + PAGE_SIZE)}>显示更多病例（{limit} / {matches.length}）</button>}
      {!loading && !matches.length && <p className="muted">没有符合筛选条件的病例。</p>}
    </section>
  </div>;
}

function RefCaseView({ caseId, requestedSlice }: { caseId: string; requestedSlice: string|null }) {
  const det = useAsync(() => api.get<RefCaseDetail>(`/api/reference/cases/${caseId}`), [caseId]);
  const [idx, setIdx] = useState<number | null>(null);
  const [view, setView] = useState<"parts" | "whole" | "none">("parts");
  const [sim, setSim] = useState<{ method: RetrievalMethod; results: RefHit[] } | null>(null);
  const [simImgs, setSimImgs] = useState<Record<string, SlicePayload>>({});
  const [papers, setPapers] = useState<(FolderItem & { slice: number | null })[]>([]);
  const [similarError, setSimilarError] = useState("");
  const pendingSimilar = useRef<AbortController>();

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
    if (!det.data?.n_slices || idx !== null) return;
    if (requestedSlice !== null && /^-?\d+$/.test(requestedSlice)) {
      setIdx(Math.max(0, Math.min(det.data.n_slices - 1, Number(requestedSlice))));
      return;
    }
    const best = [...det.data.slices].sort((a, b) => b.fg_area_px - a.fg_area_px)[0];
    setIdx(best.slice_index);
  }, [det.data, idx, requestedSlice]);
  useEffect(() => {
    setSim(null); setSimilarError("");
    return () => pendingSimilar.current?.abort();
  }, [caseId, idx]);

  const loadFrame = useCallback(async (plane:VolumePlane, index:number|undefined, signal:AbortSignal):Promise<VolumeFrame> => {
    const params = new URLSearchParams({plane});
    if (index !== undefined) params.set("slice_index",String(index));
    const f = await api.get<{width:number;height:number;plane:VolumePlane;slice_index:number;total:number;
      image:string;label_layers:Record<string,string>;spacing:number[];orientation:Orientation}>(`/api/reference/cases/${encodeURIComponent(caseId)}/frames?${params}`,signal);
    const pixels = b64ToBytes(f.image);
    if (pixels.length !== f.width*f.height) throw new Error("参考切片尺寸不匹配。");
    let overlays = view === "none" ? [] : Object.values(unpackLabelLayers(f.label_layers, pixels.length));
    if (view === "whole") {
      const foreground = new Uint8Array(pixels.length);
      for (const layer of overlays) layer.labels.forEach((value,i)=>{if (value) foreground[i]=1;});
      overlays = [{labels:foreground,palette:{1:COLORS.gt},contour:[{value:1,color:COLORS.gtLine}]}];
    }
    return {...f, gray:{case_id:caseId,width:f.width,height:f.height,data:pixels}, overlays};
  }, [caseId,view]);

  const findSimilar = async () => {
    if (idx === null) return;
    setSimilarError("");
    pendingSimilar.current?.abort();
    const controller = new AbortController();
    pendingSimilar.current = controller;
    try {
      const r = await api.get<{ method: RetrievalMethod; results: RefHit[] }>(
        `/api/reference/cases/${caseId}/slices/${idx}/similar?k=4`, controller.signal);
      if (controller.signal.aborted) return;
      setSim(r);
      const imgs: Record<string, SlicePayload> = {};
      await Promise.all(r.results.map(async (h) => {
        imgs[`${h.case_id}-${h.slice_index}`] = await api.get<SlicePayload>(
          `/api/reference/cases/${h.case_id}/slices/${h.slice_index}`, controller.signal);
      }));
      if (!controller.signal.aborted) setSimImgs(imgs);
    } catch (error) {
      if (!controller.signal.aborted) setSimilarError(error instanceof Error ? error.message : String(error));
    }
  };

  if (det.error) return <div className="page"><ErrorBox error={det.error} /></div>;
  if (det.data && !det.data.n_slices) return <div className="page"><Link to="/reference">学习参考库</Link><p role="status">尚未登记参考切片。</p></div>;
  if (!det.data || idx === null) return <div className="page"><Loading /></div>;
  const d = det.data;
  const cur = d.slices[idx];
  return (
    <div className="page">
      <div className="crumbs"><Link to="/reference">学习参考库</Link><span>/</span>{caseId}</div>
      <h1>参考病例 {caseId} <span className="tag tag-ref">参考病例 · 可看标准轮廓</span></h1>
      <p className="muted small">{d.dataset_name} · 目标：{d.target_name}</p>
      <section data-testid="ref-slice">
        <VolumeViewer key={caseId} volumeKey={caseId} loadFrame={loadFrame} indices={{[d.plane]:idx}} onSlice={(plane,index)=>{if (plane===d.plane) setIdx(index);}} />
        <p className="muted small">档案与相似切片检索 · {d.plane_zh} 第 {idx+1} 张（共 {d.n_slices} 张）</p>
      </section>
      <div className="ref-layout ref-evidence-layout">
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
            <button className={view === "parts" ? "on" : ""} onClick={() => setView("parts")}>按类别着色</button>
            <button className={view === "whole" ? "on" : ""} onClick={() => setView("whole")}>前景轮廓</button>
            <button className={view === "none" ? "on" : ""} onClick={() => setView("none")}>隐藏</button>
          </div>
          <div className="legend">
            {view === "parts" && Object.entries(d.label_names).filter(([id])=>Number(id)>0).map(([id,name])=>
              <span key={id}><i style={{ background: rgba(labelColor(Number(id))) }} />{id} · {name}</span>)}
            {view === "whole" && <span><i style={{ background: rgba(COLORS.gt) }} />前景轮廓</span>}
          </div>
          {d.has_parts
            ? <p className="small">本切片：{d.label_names["1"]} {cur.anterior_px} 像素、{d.label_names["2"]} {cur.posterior_px} 像素{cur.qualifies ? "（满足题库筛选规则）" : ""}。标注来源：{d.label_source}。</p>
            : <p className="small">本切片：{d.target_name} {cur.fg_area_px} 像素{cur.qualifies ? "（满足题库筛选规则）" : ""}。标注来源：{d.label_source}。</p>}
          {d.has_parts && <p className="muted small">据数据集论文，“前部”对应海马头部，“后部”为体部与尾部之和。方位字母由影像仿射矩阵推导；影像为局部裁剪，无法判断是左侧还是右侧海马。</p>}
          <button className="btn" onClick={findSimilar}>查找相似参考切片</button>
          {similarError && <p role="alert">{similarError}</p>}
          {sim && (
            <div className="ref-block">
              <p className="muted small">{sim.method.description} {sim.method.score_note}</p>
              <div className="ref-grid">
                {sim.results.map((h) => {
                  const im = simImgs[`${h.case_id}-${h.slice_index}`];
                  return (
                    <Link key={h.case_id} to={`/reference/${h.case_id}?slice=${h.slice_index}`} className="ref-card">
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
  );
}

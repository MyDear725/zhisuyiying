import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import { base, fetchFrame, methodTitle, type Catalog, type Version } from "../lib/imaging";
import { labelColor, unpackLabelLayers } from "../lib/volumeLabels";
import {
  archiveUrl, datasetPath, enterAnnotationWorkspace, loadDatasetCover, loadPrivateDataset,
  sampleUrl, statusName, type PrivateDataset, type PrivateDatasetDetail, type PrivateSample,
} from "../lib/privateDatasets";
import { VolumeViewer, type VolumePlane } from "./VolumeViewer";
import { SampleSurface } from "./SampleSurface";
import { ErrorBox, Loading, useAsync } from "./common";
import "./PrivateDatasets.css";

export type LoadSampleCover = (dataset: PrivateDataset, signal: AbortSignal) => Promise<string | null>;

export function useArchiveCovers(): LoadSampleCover {
  const active = useRef(0);
  const waiting = useRef<Array<() => void>>([]);
  const cache = useRef(new Map<string, string>());
  return useCallback(async (dataset, signal) => {
    const key = archiveUrl(dataset.task_id, dataset.cover_case_id ?? undefined);
    const cached = cache.current.get(key);
    if (cached) return cached;
    // 首屏可能显示多份大体积 NIfTI。卡堆和网格共享两个读取名额。
    if (active.current < 2) active.current++;
    else await new Promise<void>(resolve => waiting.current.push(resolve));
    try {
      if (signal.aborted) return null;
      const existing = cache.current.get(key);
      if (existing) return existing;
      const image = await loadDatasetCover(dataset, signal);
      if (image && !signal.aborted) {
        cache.current.set(key, image);
        if (cache.current.size > 48) cache.current.delete(cache.current.keys().next().value!);
      }
      return image;
    } finally {
      const next = waiting.current.shift();
      if (next) next(); else active.current--;
    }
  }, []);
}

export function PrivateSampleCard({ dataset, sample, featuredCover, showDataset, loadCover }: {
  dataset: PrivateDataset; sample: PrivateSample; featuredCover?: string | null; showDataset: boolean; loadCover: LoadSampleCover;
}) {
  const container = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [image, setImage] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    if (!container.current || !window.IntersectionObserver) { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect(); }
    }, { rootMargin: "50px" });
    observer.observe(container.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (!visible || featuredCover !== undefined) return;
    const controller = new AbortController();
    loadCover({ ...dataset, cover_case_id: sample.case_id }, controller.signal)
      .then(src => { if (!controller.signal.aborted) setImage(src); })
      .catch(() => { if (!controller.signal.aborted) setImage(null); });
    return () => controller.abort();
  }, [visible, dataset, sample.case_id, featuredCover, loadCover]);

  const src = featuredCover === undefined ? image : featuredCover;
  return <article className="ex-card ref-list-card private-sample-card">
    <Link to={archiveUrl(dataset.task_id, sample.case_id)}>
      <div className="ex-thumb private-thumb" ref={container}>
        {src ? <img src={src} alt={sample.name + " 轴位缩略图"} /> : <span>{src === null ? "缩略图未载入" : "读取缩略图…"}</span>}
      </div>
      <div className="ex-body">
        <div className="ex-title">{sample.name}</div>
        {sample.age_months && <span className="small muted">{sample.age_months} 月龄 · {sample.weight_group}</span>}
        {showDataset && <span className="ref-card-source">{dataset.name}</span>}
        <span className="small muted"><span className={`state-dot st-${sample.status === "completed" ? "done" : sample.status}`}>{statusName[sample.status]}</span> · {sample.has_reference ? "有参考标签" : sample.label_version_id != null ? "含标注版本" : "仅影像"}</span>
      </div>
    </Link>
    <Link className="private-sample-action" to={sampleUrl(dataset.task_id, sample, sample.label_version_id ?? undefined)}>
      {sample.status === "completed" ? "查看标注版本" : sample.status === "in_progress" ? "继续标注" : "开始标注"} →
    </Link>
  </article>;
}

export function PrivateArchive({ taskId, caseId }: { taskId: string; caseId: string }) {
  const { data, error, reload } = useAsync(() => loadPrivateDataset(taskId), [taskId]);
  if (error) return <div className="page"><ErrorBox error={error} onRetry={reload} /></div>;
  if (!data || data.task_id !== taskId) return <div className="page"><Loading /></div>;
  const sample = data.cases.find(c => c.case_id === caseId);
  if (!sample) return <div className="page"><p role="alert">此数据集中没有这份样本。</p><Link to={archiveUrl(taskId)}>返回数据集</Link></div>;
  return <SampleDetail key={sample.case_id} dataset={data} sample={sample} />;
}

function SampleDetail({ dataset, sample }: { dataset: PrivateDatasetDetail; sample: PrivateSample }) {
  const [chosenSource, setChosenSource] = useState<string>();
  const [selectedLabel, setSelectedLabel] = useState<number | null>(null);
  const label = Number(Object.keys(dataset.labels).find(value => Number(value) > 0));
  const versions = useAsync(async () => {
    const catalog = await api.get<Catalog>(base + "/imaging/tasks");
    return catalog.runs.filter(r => r.case_id === sample.case_id && r.task_id === dataset.task_id && r.label_version_id != null);
  }, [sample.case_id, dataset.task_id]);
  const versionIds = [...new Set([sample.label_version_id, ...(versions.data ?? []).map(r => r.label_version_id)]
    .map(Number).filter(id => Number.isSafeInteger(id) && id > 0))];
  const source = chosenSource ?? (sample.has_reference ? "reference" : versionIds.length ? "version:" + versionIds[0] : "image");
  const versionId = source.startsWith("version:") ? Number(source.slice(8)) : undefined;
  const foregroundLabels = Object.entries(dataset.labels).filter(([id]) => Number(id) > 0);

  const loadFrame = useCallback(async (plane: VolumePlane, index: number | undefined, signal: AbortSignal) => {
    const frame = await fetchFrame({ task_id: dataset.task_id, case_id: sample.case_id, label_value: label, plane, slice_index: index,
      display_only: true, label_version_id: versionId, include_labels: versionId !== undefined }, signal);
    if (versionId !== undefined) return { ...frame, labelLayers: frame.layers };
    if (source !== "reference") return frame;
    const params = new URLSearchParams({ plane, slice_index: String(frame.slice_index) });
    const ref = await api.get<{ label_layers: Record<string,string>; width: number; height: number }>(
      datasetPath(dataset.task_id) + "/samples/" + encodeURIComponent(sample.case_id) + "/reference?" + params, signal);
    if (!ref.label_layers || ref.width !== frame.width || ref.height !== frame.height)
      throw new Error("参考标签与当前切面尺寸不匹配。");
    return { ...frame, labelLayers: unpackLabelLayers(ref.label_layers, frame.width * frame.height) };
  }, [dataset.task_id, sample.case_id, label, source, versionId]);

  return <div className="page private-archive">
    <div className="crumbs"><Link to="/reference">学习参考库</Link><span>/</span><Link to={archiveUrl(dataset.task_id)}>{dataset.name}</Link><span>/</span>样本</div>
    <header className="private-section-head"><div><h1>{sample.name}</h1><p className="muted">{dataset.series}{sample.age_months && " · "+sample.age_months+" 月龄 · "+sample.weight_group} · {statusName[sample.status]} · {sample.has_reference ? "含配套参考标签" : versionIds.length ? "含标注版本" : "仅影像"}</p></div>
      <Link className="btn btn-primary" to={sampleUrl(dataset.task_id, sample, sample.label_version_id ?? undefined)}>
        {sample.label_version_id == null ? "开始标注" : "打开标注版本"}</Link></header>
    <SampleSurface taskId={dataset.task_id} sample={sample} selection={source} selectedLabel={source === "image" ? null : selectedLabel}
      controls={<>
        <label>3D 与切片来源
          <select value={source} onChange={e => { setChosenSource(e.target.value); setSelectedLabel(null); }}>
            <option value="image">原始影像（灰度）</option>
            {sample.has_reference && <option value="reference">参考标签（GT）</option>}
            {versionIds.map(id => {
              const run = versions.data?.find(r => Number(r.label_version_id) === id);
              return <option key={id} value={"version:" + id}>标注版本 #{id}{run && " · " + methodTitle(run.method_id)}</option>;
            })}
          </select>
        </label>
        {source !== "image" && <label>显示标签
          <select value={selectedLabel ?? "all"} onChange={e => setSelectedLabel(e.target.value === "all" ? null : Number(e.target.value))}>
            <option value="all">全部标签</option>
            {foregroundLabels.map(([id, name]) => <option key={id} value={id}>{id} · {name}</option>)}
          </select>
        </label>}
      </>} />
    {source === "image" && !sample.has_reference && !versionIds.length &&
      <p className="small muted">本例只有原始影像。点「开始标注」生成或保存分割后，即可查看各结构的颜色。</p>}
    <VolumeViewer volumeKey={sample.case_id} loadFrame={loadFrame} visibleLabel={selectedLabel} />
    {source !== "image" && <div className="legend private-legend">{foregroundLabels.filter(([id]) => selectedLabel === null || Number(id) === selectedLabel).map(([id, name]) =>
      <span key={id}><i style={{ background: `rgb(${labelColor(Number(id)).slice(0, 3).join(",")})` }} />{id} · {name}</span>)}</div>}
    <section className="panel private-versions"><h2>标注版本</h2>
      {versions.loading && <Loading />}
      {versions.error && <ErrorBox error={versions.error} onRetry={versions.reload} />}
      {versions.data?.length === 0 && <p className="muted">尚无标注版本。</p>}
      {versions.data?.map(r => <Link className="record-card" key={String(r.label_version_id)} to={sampleUrl(dataset.task_id, sample, r.label_version_id)}>
        <span>版本 #{r.label_version_id} · {methodTitle(r.method_id)}</span><span>{r.completed ? "查看完成版" : "继续编辑"} →</span></Link>)}
    </section>
  </div>;
}

export function DatasetProgress({ datasetId }: { datasetId: string }) {
  const [open, setOpen] = useState(false);
  return <details className="private-progress-details" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>查看样本与标注进度</summary>{open && <ProgressCases datasetId={datasetId} />}
  </details>;
}

function ProgressCases({ datasetId }: { datasetId: string }) {
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(12);
  const catalog = useAsync(() => { enterAnnotationWorkspace(); return api.get<Catalog>(base + "/imaging/tasks"); }, []);
  if (catalog.error) return <ErrorBox error={catalog.error} onRetry={catalog.reload} />;
  if (!catalog.data) return <Loading />;
  const tasks = catalog.data.tasks.filter(t => t.task_id === datasetId || t.dataset_id === datasetId || t.compatible_datasets?.includes(datasetId));
  const task = tasks.find(t => t.task_id === datasetId || t.dataset_id === datasetId) ?? tasks[0];
  if (!task) return null;
  const runs = new Map<string, { version: Version; completed: boolean }>();
  for (const run of catalog.data.runs) {
    if (run.task_id !== task.task_id || run.label_version_id == null) continue;
    const latest = runs.get(run.case_id);
    if (!latest) runs.set(run.case_id, { version: run.label_version_id, completed: !!run.completed });
  }
  const candidates = catalog.data.cases.filter(c => c.task_id === task.task_id && (c.dataset_id ? c.dataset_id === datasetId : !c.case_id.startsWith("target_")));
  const list = candidates.filter(c => c.name.toLowerCase().includes(q.trim().toLowerCase()));
  return <div className="private-public-progress">
    <h3>样本标注进度</h3><p className="muted small">{task.name} · 已完成 {candidates.filter(c => runs.get(c.case_id)?.completed).length} / {candidates.length}</p>
    {candidates.length > 12 && <input className="search" aria-label="筛选标注样本" value={q} placeholder="搜索样本" onChange={e => { setQ(e.target.value); setLimit(12); }} />}
    {list.slice(0, limit).map(c => {
      const r = runs.get(c.case_id);
      const params = new URLSearchParams({ dataset: task.task_id, case: c.case_id });
      if (r) { params.set("task", task.task_id); params.set("imaging_version", String(r.version)); params.set("tab", "records"); }
      return <Link key={c.case_id} className="record-card" to={"/annotation?" + params}>
        <strong>{c.name || c.case_id}</strong><span>{r ? r.completed ? "已完成" : "进行中" : "待标注"} →</span></Link>;
    })}
    {list.length > limit && <button className="btn" onClick={() => setLimit(n => n + 12)}>显示更多样本</button>}
  </div>;
}

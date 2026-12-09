// 人体部位导航：球面菜单浏览各部位的数据集，聚焦后查看数据集信息；已接入的数据集可直接开始标注。
import {
  BloodIcon, Brain02Icon, BrainCircuitIcon, HeartPulseIcon, KidneysIcon, LiverIcon, LungsIcon, ScanIcon, XRayIcon,
} from "@hugeicons/core-free-icons";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import InfiniteMenu, { type InfiniteItem } from "../components/InfiniteMenu";
import { ErrorBox, Loading, useAsync } from "../components/common";
import { api, type DatasetInfo, type DatasetsResponse } from "../lib/api";
import { datasetTile, organTile, sliceTile } from "../lib/art";
import { DatasetProgress } from "../components/PrivateArchive";
import { archiveUrl, bodyRegions, importUrl, listResourceDatasets, loadDatasetCover, type PrivateDataset } from "../lib/privateDatasets";

const ICONS: Record<string, unknown> = {
  msd_task04_hippocampus: Brain02Icon, msd_task01_braintumour: BrainCircuitIcon, msd_task02_heart: HeartPulseIcon,
  msd_task06_lung: LungsIcon, msd_task03_liver: LiverIcon, msd_task08_hepaticvessel: BloodIcon,
  msd_task09_spleen: KidneysIcon, msd_task07_pancreas: ScanIcon, msd_task10_colon: XRayIcon, msd_task05_prostate: ScanIcon,
};

function importedCell(local: PrivateDataset) {
  const labelCount = Object.keys(local.labels).filter(key => Number(key) > 0).length;
  return {
    local, id: local.task_id, region: local.region, organ: local.name, organ_en: local.series, name: local.name,
    modality: local.series, accent: "#647D8B",
    status: local.sample_count ? "installed" as const : "ready" as const,
    status_zh: local.sample_count ? "已接入" : "待导入样本",
    description: `${local.sample_count} 个样本 · ${labelCount} 个标注类别`,
  };
}

type AtlasDataset = DatasetInfo | ReturnType<typeof importedCell>;

async function loadTile(d: AtlasDataset, signal: AbortSignal) {
  let fallback = "缩略图未载入";
  if ("local" in d) {
    const cover = await loadDatasetCover(d.local, signal).catch(() => null);
    if (signal.aborted) return null;
    if (cover) return sliceTile(cover, d.organ, d.modality + " · 本机影像");
    if (!d.local.sample_count) fallback = d.status_zh;
  } else if (d.status === "installed") {
    const tile = await datasetTile(d);
    if (tile) return tile;
  } else {
    fallback = d.status === "ready" ? "配置就绪" : "未接入";
  }
  return organTile({ accent: d.accent, icon: ICONS[d.id] ?? ScanIcon, title: d.organ, subtitle: d.organ_en || d.modality, status: fallback });
}

function entryUrl(d: AtlasDataset) {
  if (d.status === "installed") return "/annotation?dataset=" + encodeURIComponent(d.id);
  if ("local" in d) return importUrl(d.id);
  return null;
}

function entryLabel(d: AtlasDataset) {
  if (d.status === "installed") return "开始标注";
  return "local" in d ? "导入样本" : "查看接入方式";
}

export default function Atlas() {
  const nav = useNavigate();
  const [params] = useSearchParams();
  const requestedId = params.get("dataset");
  const { data, error, loading, reload } = useAsync(() => api.get<DatasetsResponse>("/api/datasets"), []);
  const openWorkspace = requestedId?.startsWith("private_") === true;
  const imported = useAsync(() => listResourceDatasets(openWorkspace), [openWorkspace]);
  const waiting = (loading && !data) || (imported.loading && !imported.data);
  const [tiles, setTiles] = useState<Record<string, string>>({});
  const [active, setActive] = useState(0);
  const [focusReq, setFocusReq] = useState<{ i: number; k: number } | null>(null);

  const regions = useMemo(() => {
    const result = [...(data?.regions ?? [])];
    for (const [id, name] of Object.entries(bodyRegions)) {
      if (imported.data?.datasets.some(d => d.region === id) && !result.some(r => r.id === id)) {
        result.push({ id, name, name_en: id.charAt(0).toUpperCase() + id.slice(1) });
      }
    }
    return result;
  }, [data, imported.data]);
  const list: AtlasDataset[] = useMemo(() => {
    const order = regions.map(r => r.id);
    return [...(data?.datasets ?? []), ...(imported.data?.datasets ?? []).map(importedCell)]
      .sort((a, b) => order.indexOf(a.region) - order.indexOf(b.region));
  }, [data, imported.data, regions]);

  useEffect(() => {
    if (waiting) return;
    const abort = new AbortController();
    list.forEach(async (d) => {
      const img = await loadTile(d, abort.signal);
      if (img && !abort.signal.aborted) setTiles(t => ({ ...t, [d.id]: img }));
    });
    return () => abort.abort();
  }, [list, waiting]);

  useEffect(() => {
    if (waiting || !requestedId) return;
    const i = list.findIndex(d => d.id === requestedId);
    if (i >= 0) setFocusReq(prev => ({ i, k: (prev?.k ?? 0) + 1 }));
  }, [requestedId, list, waiting]);

  const focus = (i: number) => setFocusReq(prev => ({ i, k: (prev?.k ?? 0) + 1 }));

  const items: InfiniteItem[] = useMemo(() => list.map((d) => ({
    image: tiles[d.id] ?? "",
    title: "local" in d ? d.name : `${d.organ} · ${d.organ_en}`,
    description: d.description,
    badge: d.status_zh,
    actionLabel: entryLabel(d),
  })), [list, tiles]);
  const cur = list[active];
  const regionName = (id: string) => regions.find(r => r.id === id)?.name ?? id;
  const actionUrl = cur && entryUrl(cur);

  const activate = (_: InfiniteItem, i: number) => {
    const url = entryUrl(list[i]);
    if (url) nav(url);
    else document.getElementById("atlas-detail")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="page atlas">
      <header className="section-head">
        <div><span className="eyebrow">Body atlas</span><h1>人体部位导航</h1></div>
        <Link className="btn" to={importUrl()}>导入数据集</Link>
      </header>
      <p className="muted lead-sm">选择身体区域和数据集，或拖动球面浏览。点击图块可查看详情，再次点击即可进入。</p>

      {waiting && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      {imported.error && <ErrorBox error={imported.error} onRetry={imported.reload} />}
      {!waiting && list.length > 0 && (
        <>
          <div className="region-bar" role="group" aria-label="按身体区域聚焦">
            {regions.map((r) => {
              const first = list.findIndex((d) => d.region === r.id);
              const n = list.filter((d) => d.region === r.id).length;
              return (
                <button key={r.id} className={`region-chip ${cur?.region === r.id ? "on" : ""}`} disabled={first < 0}
                  aria-pressed={cur?.region === r.id} onClick={() => focus(first)} data-testid={`region-${r.id}`}>
                  {r.name}<small>{r.name_en} · {n}</small>
                </button>
              );
            })}
          </div>
          {cur && <div className="region-bar">
            <div className="seg" role="group" aria-label={regionName(cur.region) + "数据集"}>
              {list.map((d, i) => d.region === cur.region && <button type="button" key={d.id}
                data-testid={`atlas-dataset-${d.id}`} aria-pressed={i === active} className={i === active ? "on" : ""}
                onClick={() => focus(i)}>{d.organ}</button>)}
            </div>
          </div>}
          <div className="atlas-stage">
            <InfiniteMenu
              key={list.length}
              items={items}
              count={120}
              tileSize={0.63}
              roundness={0.2}
              zoom={1.65}
              pullBack={1}
              stretch={0.6}
              inertia={0.6}
              autoplay={focusReq === null ? 4 : 0}
              grayscale
              dim={0.5}
              intro
              showInfo
              theme="light"
              accentColor={cur?.accent ?? "#E07A5F"}
              onActivate={activate}
              onActiveChange={setActive}
              focusRequest={focusReq}
            />
          </div>

          {cur && (
            <section id="atlas-detail" className="panel atlas-detail" data-testid="atlas-detail" style={{ ["--accent" as string]: cur.accent }}>
              <div className="atlas-detail-head">
                <div>
                  <span className="eyebrow">{regionName(cur.region)} · {cur.organ_en}</span>
                  <h2>{cur.organ}<span className={`status-pill st-${cur.status}`}>{cur.status_zh}</span></h2>
                  <p className="muted">{cur.description}</p>
                </div>
                {actionUrl && (
                  <div className="atlas-cta">
                    <Link className="btn btn-primary" to={actionUrl} data-testid="atlas-enter">{entryLabel(cur)}</Link>
                    <Link className="btn" to={archiveUrl(cur.id)}>参考库</Link>
                  </div>
                )}
              </div>
              <dl className="kv-grid">
                <div><dt>数据集</dt><dd>{cur.name}</dd></div>
                <div><dt>成像</dt><dd>{cur.modality}</dd></div>
                {"local" in cur ? <>
                  <div><dt>本机已导入</dt><dd>{cur.local.sample_count} 个样本</dd></div>
                  <div><dt>标注进度</dt><dd>已完成 {cur.local.completed_count} · 进行中 {cur.local.in_progress_count} · 待标注 {cur.local.sample_count - cur.local.completed_count - cur.local.in_progress_count}</dd></div>
                </> : <>
                  <div><dt>任务</dt><dd>{cur.task}</dd></div>
                  <div><dt>病例（训练 / 测试）</dt><dd>{cur.n_train ?? "—"} / {cur.n_test ?? "—"}</dd></div>
                  <div><dt>许可</dt><dd>{cur.license}</dd></div>
                  {cur.status === "installed" && <div><dt>本机已导入</dt><dd>{cur.n_cases} 个病例 · {cur.n_exercises} 道题 · 参考库 {cur.n_reference}</dd></div>}
                </>}
              </dl>
              {cur.status === "installed" && <DatasetProgress key={cur.id} datasetId={cur.id} />}
              {!("local" in cur) && cur.status === "ready" && (
                <div className="install-box">
                  <p>导入配置已就绪（<span className="mono">config/</span> 下），在服务器上运行以下命令即可下载并导入，完成后刷新本页：</p>
                  <pre className="code">{cur.install_command}</pre>
                </div>
              )}
              {cur.status === "catalog" && (
                <div className="install-box">
                  <p>该数据集已登记，但还没有导入配置。教师可以按 <span className="mono">docs/08_数据集接入指南.md</span> 编写配置（标签、训练目标、切面、切片筛选等），通过“题库管理 → 数据集”注册，或放在 <span className="mono">config/datasets/</span> 并在 <span className="mono">config/catalog.json</span> 中引用。</p>
                  {cur.requires && <p className="warn-text small">注意：{cur.requires}</p>}
                </div>
              )}
              {"url" in cur && cur.url && <p className="muted small">数据来源：<span className="mono">{cur.url}</span></p>}
            </section>
          )}
        </>
      )}
    </div>
  );
}

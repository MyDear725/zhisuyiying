// 人体部位导航：球面菜单浏览各部位的数据集，聚焦后查看数据集信息；已接入的数据集可直接进入练习。
import {
  BloodIcon, Brain02Icon, BrainCircuitIcon, HeartPulseIcon, KidneysIcon, LiverIcon, LungsIcon, ScanIcon, XRayIcon,
} from "@hugeicons/core-free-icons";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import InfiniteMenu, { type InfiniteItem } from "../components/InfiniteMenu";
import { ErrorBox, Loading, useAsync } from "../components/common";
import { api, type DatasetInfo, type DatasetsResponse } from "../lib/api";
import { datasetTile, organTile } from "../lib/art";

const ICONS: Record<string, unknown> = {
  msd_task04_hippocampus: Brain02Icon, msd_task01_braintumour: BrainCircuitIcon, msd_task02_heart: HeartPulseIcon,
  msd_task06_lung: LungsIcon, msd_task03_liver: LiverIcon, msd_task08_hepaticvessel: BloodIcon,
  msd_task09_spleen: KidneysIcon, msd_task07_pancreas: ScanIcon, msd_task10_colon: XRayIcon, msd_task05_prostate: ScanIcon,
};

export default function Atlas() {
  const nav = useNavigate();
  const { data, error, loading, reload } = useAsync(() => api.get<DatasetsResponse>("/api/datasets"), []);
  const [tiles, setTiles] = useState<Record<string, string>>({});
  const [active, setActive] = useState(0);
  const [focusReq, setFocusReq] = useState<{ i: number; k: number } | null>(null);

  // 按身体区域排序（头 → 胸 → 腹 → 盆腔），使相邻图块属于相邻部位
  const list: DatasetInfo[] = useMemo(() => {
    if (!data) return [];
    const order = data.regions.map((r) => r.id);
    return [...data.datasets].sort((a, b) => order.indexOf(a.region) - order.indexOf(b.region));
  }, [data]);

  useEffect(() => {
    let alive = true;
    list.forEach(async (d) => {
      const url = d.status === "installed"
        ? await datasetTile(d)
        : null;
      const img = url ?? await organTile({ accent: d.accent, icon: ICONS[d.id] ?? ScanIcon, title: d.organ, subtitle: d.organ_en || d.modality, status: d.status === "ready" ? "配置就绪" : "未接入" });
      if (alive) setTiles((t) => ({ ...t, [d.id]: img }));
    });
    return () => { alive = false; };
  }, [list]);

  const items: InfiniteItem[] = useMemo(() => list.map((d) => ({
    image: tiles[d.id] ?? "",
    title: `${d.organ} · ${d.organ_en}`,
    description: d.description,
    badge: d.status_zh,
    actionLabel: d.status === "installed" ? "进入练习" : "查看接入方式",
  })), [list, tiles]);
  const cur = list[active];
  const regionName = (id: string) => data?.regions.find((r) => r.id === id)?.name ?? id;

  const activate = (_: InfiniteItem, i: number) => {
    const d = list[i];
    if (d.status === "installed") nav(`/bank?dataset=${d.id}`);
    else document.getElementById("atlas-detail")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  return (
    <div className="page atlas">
      <span className="eyebrow">Body atlas</span>
      <h1>人体部位导航</h1>
      <p className="muted lead-sm">拖动球面浏览各个部位，点击图块聚焦，再次点击（或按“进入练习”）进入对应数据集。已接入的部位图块使用该数据集参考库的真实切片；未接入的部位显示示意图标，并给出接入方式。</p>

      {loading && !data && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      {data && (
        <>
          <div className="region-bar" role="group" aria-label="按身体区域聚焦">
            {data.regions.map((r) => {
              const first = list.findIndex((d) => d.region === r.id);
              const n = list.filter((d) => d.region === r.id).length;
              return (
                <button key={r.id} className={`region-chip ${cur?.region === r.id ? "on" : ""}`} disabled={first < 0}
                  onClick={() => setFocusReq({ i: first, k: Date.now() })} data-testid={`region-${r.id}`}>
                  {r.name}<small>{r.name_en} · {n}</small>
                </button>
              );
            })}
          </div>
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
                {cur.status === "installed" && (
                  <div className="atlas-cta">
                    <Link className="btn btn-primary" to={`/bank?dataset=${cur.id}`} data-testid="atlas-enter">进入练习</Link>
                    <Link className="btn" to={`/reference?dataset=${cur.id}`}>参考库</Link>
                  </div>
                )}
              </div>
              <dl className="kv-grid">
                <div><dt>数据集</dt><dd>{cur.name}</dd></div>
                <div><dt>成像</dt><dd>{cur.modality}</dd></div>
                <div><dt>任务</dt><dd>{cur.task}</dd></div>
                <div><dt>病例（训练 / 测试）</dt><dd>{cur.n_train ?? "—"} / {cur.n_test ?? "—"}</dd></div>
                <div><dt>许可</dt><dd>{cur.license}</dd></div>
                {cur.status === "installed" && <div><dt>本机已导入</dt><dd>{cur.n_cases} 个病例 · {cur.n_exercises} 道题 · 参考库 {cur.n_reference}</dd></div>}
              </dl>
              {cur.status === "ready" && (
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
              {cur.url && <p className="muted small">数据来源：<span className="mono">{cur.url}</span>（Medical Segmentation Decathlon）</p>}
            </section>
          )}
        </>
      )}
    </div>
  );
}

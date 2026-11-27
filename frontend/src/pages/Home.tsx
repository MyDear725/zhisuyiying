import {
  ArrowRight01Icon, Globe02Icon, Book02Icon, Bookmark02Icon, ChartLineData01Icon, Clock01Icon, Quiz01Icon, SparklesIcon, Task01Icon,
} from "@hugeicons/core-free-icons";
import { HugeiconsIcon } from "@hugeicons/react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import ChromaGrid, { type ChromaItem } from "../components/ChromaGrid";
import { AssistTag, Empty, ErrorBox, Loading, fmtDice, fmtTime, useAsync } from "../components/common";
import { api, type HomeData, type Meta } from "../lib/api";
import { loadReferenceArt, type ArtSpec } from "../lib/art";

interface Module { key: string; title: string; subtitle: (h: HomeData["summary"] | undefined) => string; url: string; accent: string; art: ArtSpec; icon: typeof Task01Icon; meta: string }

// 首页插图与图例固定使用默认数据集（海马）
const DEFAULT_DS = "msd_task04_hippocampus";

const MODULES: Module[] = [
  { key: "bank", title: "练习题库", subtitle: (s) => `${s?.published_exercises ?? "—"} 道已发布题目 · 自主勾画整个海马`, url: "/bank", accent: "#60a5fa", art: { style: "tint", accent: "#60a5fa" }, icon: Task01Icon, meta: "Practice" },
  { key: "exam", title: "测验模式", subtitle: () => "独立评估集 · 无提示、无参考", url: "/bank?mode=exam", accent: "#c084fc", art: { style: "plain", accent: "#c084fc", zoom: 1.2 }, icon: Quiz01Icon, meta: "Assessment" },
  { key: "ref", title: "学习参考库", subtitle: (s) => `${s?.reference_cases ?? "—"} 个病例 · 可查看前部 / 后部标准轮廓`, url: "/reference", accent: "#fbbf24", art: { style: "parts" }, icon: Book02Icon, meta: "Atlas" },
  { key: "review", title: "错题复习", subtitle: (s) => (s && s.mistakes > 0 ? `${s.mistakes} 道错题 · 基于真实记录推荐` : "Dice 偏低或漏画较多时自动推荐"), url: "/review", accent: "#fb7185", art: { style: "tint", accent: "#fb7185", zoom: 1.15 }, icon: Bookmark02Icon, meta: "Review" },
  { key: "history", title: "学习记录", subtitle: (s) => (s && s.submitted_attempts > 0 ? `${s.submitted_attempts} 次提交 · Dice 趋势与前后对比` : "Dice 趋势、提示使用与前后对比"), url: "/history", accent: "#34d399", art: { style: "tint", accent: "#34d399" }, icon: ChartLineData01Icon, meta: "Progress" },
  { key: "atlas", title: "人体部位导航", subtitle: () => "按部位浏览数据集 · 支持接入新数据集", url: "/atlas", accent: "#81B29A", art: { style: "tint", accent: "#81B29A", zoom: 1.3 }, icon: Globe02Icon, meta: "Atlas" },
];

export default function Home() {
  const home = useAsync(() => api.get<HomeData>("/api/home"), []);
  const meta = useAsync(() => api.get<Meta>("/api/meta"), []);
  const [art, setArt] = useState<{ case_id: string; slice_index: number; url: string }[]>([]);
  const [heroArt, setHeroArt] = useState<{ case_id: string; slice_index: number; url: string } | null>(null);
  useEffect(() => {
    let alive = true;
    loadReferenceArt(MODULES.map((m) => m.art), undefined, DEFAULT_DS).then((a) => alive && setArt(a)).catch(() => undefined);
    loadReferenceArt([{ style: "parts", zoom: 1.0 }], { width: 900, height: 640 }, DEFAULT_DS).then((a) => alive && setHeroArt(a[0] ?? null)).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  const s = home.data?.summary;

  const items: ChromaItem[] = MODULES.map((m, i) => ({
    image: art[i]?.url ?? "",
    alt: art[i] ? `学习参考库病例 ${art[i].case_id} 矢状面 x=${art[i].slice_index}` : m.title,
    title: m.title,
    subtitle: m.subtitle(s),
    accent: m.accent,
    url: m.url,
    meta: m.meta,
    icon: <HugeiconsIcon icon={m.icon} size={18} strokeWidth={1.7} />,
    badge: art[i] ? `参考 ${art[i].case_id}` : undefined,
  }));

  const hasRecords = !!s && (s.submitted_attempts > 0 || s.in_progress.length > 0);

  return (
    <div className="page home">
      <section className="hero">
        <div className="hero-copy">
          <span className="pill"><HugeiconsIcon icon={SparklesIcon} size={14} /> 教学辅助 · 非诊断用途</span>
          <h1 className="display">在真实 MRI 上，<br /><span className="grad">亲手勾画海马。</span></h1>
          <p className="lead">在真实切片上自主勾画，按需查看相似参考病例。提交后与数据集标准标注逐像素对照，再通过错题本反复练习，直到形成稳定的识别能力。</p>
          <div className="hero-cta">
            <Link to="/bank" className="btn btn-primary btn-lg">开始练习 <HugeiconsIcon icon={ArrowRight01Icon} size={18} /></Link>
            <Link to="/reference" className="btn btn-ghost btn-lg">浏览参考库</Link>
          </div>
          <dl className="hero-facts">
            <div><dt>已发布题目</dt><dd>{s?.published_exercises ?? "—"}</dd></div>
            <div><dt>参考病例</dt><dd>{s?.reference_cases ?? "—"}</dd></div>
            <div><dt>切面</dt><dd>{meta.data?.plane_zh ?? "—"}</dd></div>
            <div><dt>训练目标</dt><dd>{meta.data?.training_target.name ?? "—"}</dd></div>
          </dl>
        </div>
        <figure className="hero-visual">
          <div className="hero-frame">
            {heroArt ? <img src={heroArt.url} alt={`学习参考库病例 ${heroArt.case_id} 的矢状面切片与标准轮廓`} /> : <div className="hero-ph" />}
            <span className="hv-ori hv-top">S</span><span className="hv-ori hv-left">A</span><span className="hv-ori hv-right">P</span><span className="hv-ori hv-bottom">I</span>
            <div className="hero-scan" aria-hidden />
          </div>
          <figcaption>
            <span><i className="dot dot-a" />{meta.data?.dataset.label_names?.["1"] ?? "前部"}</span>
            <span><i className="dot dot-p" />{meta.data?.dataset.label_names?.["2"] ?? "后部"}</span>
            {heroArt && <span className="muted">参考库 {heroArt.case_id} · x={heroArt.slice_index}</span>}
          </figcaption>
        </figure>
      </section>

      <section className="section">
        <div className="section-head">
          <div>
            <span className="eyebrow">Explore</span>
            <h2>选择你的学习路径</h2>
          </div>
          <p className="muted small">卡片插图来自学习参考库的真实切片与数据集标注，不包含任何练习或测验题目的答案。</p>
        </div>
        <ChromaGrid
          items={items}
          reveal="spotlight"
          columns={3}
          minCardWidth={240}
          gap={16}
          radius={340}
          aspectRatio="3 / 2"
          cardRadius={22}
          showInfo
          frame={false}
          softness={0.6}
          damping={0.45}
          fadeOut={0.6}
          grayscale={1}
          dim={0.12}
          glow={0.5}
          borderGlow={1}
        />
      </section>

      <section className="section">
        <div className="section-head">
          <div>
            <span className="eyebrow">Your progress</span>
            <h2>我的学习概况</h2>
          </div>
          {hasRecords && <Link to="/history" className="more-link">全部记录 <HugeiconsIcon icon={ArrowRight01Icon} size={16} /></Link>}
        </div>
        {home.loading && !s && <Loading />}
        {home.error && <ErrorBox error={home.error} onRetry={home.reload} />}
        {s && !hasRecords && (
          <Empty title="还没有练习记录">
            <p>题库中共有 {s.published_exercises} 道已发布题目，学习参考库中有 {s.reference_cases} 个带标准轮廓的参考病例。完成第一次提交后，这里会显示基于真实记录的统计。</p>
            <Link className="btn btn-primary" to="/bank">去做第一题</Link>
          </Empty>
        )}
        {s && hasRecords && (
          <>
            <div className="stat-row">
              <div className="stat"><b>{s.submitted_attempts}</b><span>已提交作答</span></div>
              <div className="stat"><b>{s.completed_exercises}<small> / {s.published_exercises}</small></b><span>完成题目</span></div>
              <div className="stat"><b>{fmtDice(s.mean_latest_dice)}</b><span>各题最近一次 Dice 均值</span></div>
              <div className="stat"><b>{s.independent_attempts}<small> / {s.assisted_attempts}</small></b><span>自主 / 辅助作答</span></div>
            </div>
            <div className="home-cols">
              {s.in_progress.length > 0 && (
                <div className="panel">
                  <h3><HugeiconsIcon icon={Clock01Icon} size={17} /> 未完成的作答</h3>
                  <ul className="rows">{s.in_progress.map((a) => <li key={a.id}><Link to={`/practice/${a.exercise_id}`}>{a.title}</Link><span className="muted small">草稿 {fmtTime(a.updated_at)}</span></li>)}</ul>
                </div>
              )}
              {s.recent.length > 0 && (
                <div className="panel">
                  <h3><HugeiconsIcon icon={ChartLineData01Icon} size={17} /> 最近提交</h3>
                  <ul className="rows">{s.recent.map((a) => <li key={a.id}><span><Link to={`/result/${a.id}`}>{a.title}</Link> <span className="muted small">第 {a.attempt_no} 次</span></span><span className="row-end"><b className="dice-chip">{fmtDice(a.dice)}</b><AssistTag level={a.max_hint_level} /></span></li>)}</ul>
                </div>
              )}
              {home.data!.recommendations.items.length > 0 && (
                <div className="panel">
                  <h3><HugeiconsIcon icon={Bookmark02Icon} size={17} /> 推荐复习</h3>
                  <ul className="rows">{home.data!.recommendations.items.map((r) => <li key={r.exercise.id} className="rows-stack"><Link to={`/practice/${r.exercise.id}`}>{r.exercise.title}</Link><span className="muted small">{r.reasons.join("；")}</span></li>)}</ul>
                  <Link to="/review" className="more-link">查看全部推荐 <HugeiconsIcon icon={ArrowRight01Icon} size={16} /></Link>
                </div>
              )}
            </div>
          </>
        )}
      </section>

    </div>
  );
}

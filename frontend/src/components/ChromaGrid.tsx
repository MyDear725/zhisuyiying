// 聚光灯色彩网格：指针附近的卡片显示彩色，其余卡片灰度、变暗；指针离开后渐隐回灰度。
// 触屏设备（无悬停）上不启用灰度遮罩，卡片始终以彩色显示。
import { useEffect, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";

export interface ChromaItem {
  image: string;
  title: string;
  subtitle?: string;
  accent?: string;
  /** 站内路由（react-router）或外部链接（http 开头）。 */
  url?: string;
  /** 右上角小标签，如数量。 */
  badge?: ReactNode;
  /** 卡片底部右侧的辅助信息。 */
  meta?: ReactNode;
  alt?: string;
  icon?: ReactNode;
}

export interface ChromaGridProps {
  items: ChromaItem[];
  reveal?: "spotlight" | "hover" | "none";
  columns?: number;
  minCardWidth?: number;
  gap?: number;
  /** 聚光灯半径（像素）。 */
  radius?: number;
  aspectRatio?: string;
  cardRadius?: number;
  showInfo?: boolean;
  /** true：图像外留出相框边距；false：图像铺满卡片，信息叠加在底部。 */
  frame?: boolean;
  /** 聚光灯边缘柔和度（0–1）。 */
  softness?: number;
  /** 聚光灯跟随的阻尼时间（秒）。 */
  damping?: number;
  /** 指针离开后恢复灰度的时长（秒）。 */
  fadeOut?: number;
  /** 聚光灯外的灰度程度（0–1）。 */
  grayscale?: number;
  /** 聚光灯外的变暗程度（0–1）。 */
  dim?: number;
  /** 卡片内部跟随指针的光晕强度（0–1）。 */
  glow?: number;
  /** 卡片边框跟随指针的高光强度（0–1）。 */
  borderGlow?: number;
  className?: string;
}

export default function ChromaGrid({
  items, reveal = "spotlight", columns = 3, minCardWidth = 180, gap = 12, radius = 260,
  aspectRatio = "3 / 2", cardRadius = 22, showInfo = true, frame = false, softness = 0.6,
  damping = 0.45, fadeOut = 0.6, grayscale = 1, dim = 0.12, glow = 0.5, borderGlow = 1, className = "",
}: ChromaGridProps) {
  const root = useRef<HTMLDivElement>(null);
  const fade = useRef<HTMLDivElement>(null);
  const pos = useRef({ x: 0, y: 0, tx: 0, ty: 0, raf: 0, last: 0 });
  // 触屏 / 无悬停设备：不做灰度遮罩，直接彩色显示
  const [touch] = useState(() => typeof window !== "undefined" && !!window.matchMedia?.("(hover: none), (pointer: coarse)").matches);
  reveal = touch && reveal === "spotlight" ? "none" : reveal;

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const p = pos.current;
    p.x = p.tx = r.width / 2;
    p.y = p.ty = r.height / 2;
    el.style.setProperty("--x", `${p.x}px`);
    el.style.setProperty("--y", `${p.y}px`);
    return () => cancelAnimationFrame(p.raf);
  }, []);

  const tick = (t: number) => {
    const el = root.current;
    const p = pos.current;
    if (!el) return;
    const dt = p.last ? Math.min(0.1, (t - p.last) / 1000) : 1 / 60;
    p.last = t;
    const k = damping <= 0 ? 1 : 1 - Math.exp(-dt / (damping * 0.3));
    p.x += (p.tx - p.x) * k;
    p.y += (p.ty - p.y) * k;
    el.style.setProperty("--x", `${p.x.toFixed(1)}px`);
    el.style.setProperty("--y", `${p.y.toFixed(1)}px`);
    if (Math.abs(p.tx - p.x) > 0.3 || Math.abs(p.ty - p.y) > 0.3) p.raf = requestAnimationFrame(tick);
    else { p.raf = 0; p.last = 0; }
  };

  const onMove = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType === "touch") return;
    const el = root.current!;
    const r = el.getBoundingClientRect();
    const p = pos.current;
    p.tx = e.clientX - r.left;
    p.ty = e.clientY - r.top;
    if (!p.raf) p.raf = requestAnimationFrame(tick);
    if (fade.current) fade.current.style.opacity = "0";
  };
  const onLeave = () => { if (fade.current) fade.current.style.opacity = "1"; };

  const onCardMove = (e: PointerEvent<HTMLElement>) => {
    const c = e.currentTarget;
    const r = c.getBoundingClientRect();
    c.style.setProperty("--mx", `${e.clientX - r.left}px`);
    c.style.setProperty("--my", `${e.clientY - r.top}px`);
  };

  const s = Math.max(0, Math.min(1, softness));
  const vars = {
    "--r": `${radius}px`,
    "--cols": columns,
    "--min-w": `${minCardWidth}px`,
    "--gap": `${gap}px`,
    "--aspect": aspectRatio,
    "--card-r": `${cardRadius}px`,
    "--inner": `${Math.round((1 - s) * 70)}%`,
    "--filter": `grayscale(${grayscale}) brightness(${1 - dim})`,
    "--fade": `${fadeOut}s`,
    "--glow": glow,
    "--border-glow": borderGlow,
  } as CSSProperties;

  return (
    <div
      ref={root}
      className={`chroma-grid reveal-${reveal} ${frame ? "chroma-framed" : "chroma-bleed"} ${className}`}
      style={vars}
      onPointerMove={reveal === "spotlight" ? onMove : undefined}
      onPointerLeave={reveal === "spotlight" ? onLeave : undefined}
    >
      {items.map((it, i) => {
        const cardStyle = { "--accent": it.accent ?? "#a1a1aa" } as CSSProperties;
        const body = (
          <>
            <div className="chroma-media">
              {it.image ? <img src={it.image} alt={it.alt ?? it.title} draggable={false} /> : <div className="chroma-ph" aria-hidden />}
              {it.badge !== undefined && <span className="chroma-badge">{it.badge}</span>}
            </div>
            {showInfo && (
              <footer className="chroma-info">
                <div className="chroma-text">
                  <h3 className="chroma-title">{it.icon}{it.title}</h3>
                  {it.subtitle && <p className="chroma-sub">{it.subtitle}</p>}
                </div>
                {it.meta && <span className="chroma-meta">{it.meta}</span>}
              </footer>
            )}
          </>
        );
        const props = { className: "chroma-card", style: cardStyle, onPointerMove: onCardMove };
        if (!it.url) return <article key={i} {...props}>{body}</article>;
        if (/^https?:/.test(it.url)) return <a key={i} href={it.url} target="_blank" rel="noreferrer" {...props}>{body}</a>;
        return <Link key={i} to={it.url} {...props}>{body}</Link>;
      })}
      {reveal === "spotlight" && <div className="chroma-overlay" aria-hidden />}
      {reveal === "spotlight" && <div ref={fade} className="chroma-fade" aria-hidden />}
    </div>
  );
}

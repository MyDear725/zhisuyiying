// 文件夹：合上时纸张从夹口露出一角；点击（或悬停）打开，纸张升起并展开，点击纸张可放大查看。
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";

export interface FolderItem {
  title: string;
  image?: string;
  subtitle?: string;
  /** 纸张上的自定义内容（无图时显示）。 */
  content?: ReactNode;
  /** 放大视图中的操作按钮。 */
  actionLabel?: string;
}

export interface FolderProps {
  label: string;
  items: FolderItem[];
  onItemClick?: (item: FolderItem, index: number) => void;
  /** flap：前盖向前翻开；book：前盖像书一样向左翻开。 */
  mode?: "flap" | "book";
  variant?: "solid" | "glass";
  /** spread：纸张扇形展开；stack：纸张竖直升起。 */
  layout?: "spread" | "stack";
  color?: string;
  paperColor?: string;
  tabPosition?: "left" | "right";
  openOn?: "click" | "hover";
  size?: number;
  frost?: number;
  tilt?: number;
  speed?: number;
  bounce?: number;
  peek?: boolean;
  intro?: boolean;
  draggable?: boolean;
  zoomOnClick?: boolean;
  theme?: "dark" | "light";
  defaultOpen?: boolean;
  className?: string;
}

export default function Folder({
  label, items, onItemClick, mode = "flap", variant = "solid", layout = "spread", color = "#3d8bff",
  paperColor = "#ffffff", tabPosition = "right", openOn = "click", size = 1, frost = 0.25, tilt = 0.5, speed = 1,
  bounce = 0.4, peek = true, intro = true, draggable = true, zoomOnClick = true, theme = "dark", defaultOpen = false,
  className = "",
}: FolderProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [zoomed, setZoomed] = useState<number | null>(null);
  const [tl, setTl] = useState({ x: 0, y: 0 });
  const [drag, setDrag] = useState<{ i: number; dx: number; dy: number } | null>(null);
  const start = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

  useEffect(() => {
    if (!intro || reduce || defaultOpen) return;
    const a = window.setTimeout(() => setOpen(true), 500);
    const b = window.setTimeout(() => setOpen(false), 1500);
    return () => { window.clearTimeout(a); window.clearTimeout(b); };
  }, [intro, reduce, defaultOpen]);

  useEffect(() => {
    if (zoomed === null) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setZoomed(null); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [zoomed]);

  const dur = Math.round(560 / Math.max(0.2, speed));
  const ease = `cubic-bezier(.34, ${(1 + bounce * 1.4).toFixed(2)}, .64, 1)`;
  const n = items.length;
  const shown = items.slice(0, 5);

  const paperTf = (i: number) => {
    const m = shown.length;
    const c = i - (m - 1) / 2;
    if (!open) return `translate(${c * 4}px, ${peek ? -14 - i * 3 : 6}px) rotate(${c * 1.5}deg)`;
    if (layout === "stack") return `translate(${c * 8}px, ${-110 - i * 14}px) rotate(${c * 2}deg)`;
    return `translate(${c * 66}px, ${-118 + Math.abs(c) * 14}px) rotate(${c * 8}deg)`;
  };

  const onMove = (e: React.PointerEvent) => {
    if (tilt > 0 && e.pointerType !== "touch" && root.current) {
      const r = root.current.getBoundingClientRect();
      setTl({ x: ((e.clientX - r.left) / r.width - 0.5) * 2, y: ((e.clientY - r.top) / r.height - 0.5) * 2 });
    }
    if (drag && start.current) {
      const dx = e.clientX - start.current.x, dy = e.clientY - start.current.y;
      if (Math.abs(dx) + Math.abs(dy) > 5) start.current.moved = true;
      setDrag({ ...drag, dx, dy });
    }
  };

  const paperDown = (e: React.PointerEvent, i: number) => {
    e.stopPropagation();
    if (!open) return;
    start.current = { x: e.clientX, y: e.clientY, moved: false };
    if (draggable) {
      (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
      setDrag({ i, dx: 0, dy: 0 });
    }
  };
  const paperUp = (e: React.PointerEvent, i: number) => {
    e.stopPropagation();
    const moved = start.current?.moved;
    start.current = null;
    setDrag(null);
    if (!open || moved) return;
    if (zoomOnClick) setZoomed(i);
    else onItemClick?.(items[i], i);
  };

  const vars = {
    "--fd-color": color, "--fd-paper": paperColor, "--fd-size": size, "--fd-frost": `${frost * 24}px`,
  } as CSSProperties;

  return (
    <div
      ref={root}
      className={`fd fd-${mode} fd-${variant} fd-${theme} fd-tab-${tabPosition} ${open ? "is-open" : ""} ${className}`}
      style={vars}
      onPointerMove={onMove}
      onPointerLeave={() => { setTl({ x: 0, y: 0 }); if (openOn === "hover") setOpen(false); }}
      onPointerEnter={() => { if (openOn === "hover") setOpen(true); }}
    >
      <div className="fd-scale">
        <div className="fd-body" style={{ transform: `rotateX(${(-tl.y * 10 * tilt).toFixed(2)}deg) rotateY(${(tl.x * 14 * tilt).toFixed(2)}deg)` }}>
          <button
            type="button"
            className="fd-hit"
            aria-expanded={open}
            aria-label={`${open ? "合上" : "打开"}文件夹：${label}（${n} 份）`}
            onClick={() => openOn === "click" && setOpen((o) => !o)}
            data-testid="folder-toggle"
          />
          <div className="fd-back"><span className="fd-tab">{label}<em>{n}</em></span></div>
          <div className="fd-papers">
            {shown.map((it, i) => {
              const isDrag = drag?.i === i;
              const st: CSSProperties = {
                transform: isDrag ? `${paperTf(i)} translate(${drag!.dx}px, ${drag!.dy}px)` : paperTf(i),
                transition: isDrag ? "none" : `transform ${dur}ms ${ease} ${open ? i * 45 : (shown.length - i) * 25}ms`,
                zIndex: 2 + i,
              };
              return (
                <div
                  key={i}
                  className="fd-paper"
                  style={st}
                  role={open ? "button" : undefined}
                  tabIndex={open ? 0 : -1}
                  aria-label={open ? `查看：${it.title}` : undefined}
                  onPointerDown={(e) => paperDown(e, i)}
                  onPointerUp={(e) => paperUp(e, i)}
                  onKeyDown={(e) => { if (open && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); zoomOnClick ? setZoomed(i) : onItemClick?.(it, i); } }}
                  data-testid={`folder-paper-${i}`}
                >
                  {it.image ? <img src={it.image} alt="" draggable={false} /> : <div className="fd-paper-text">{it.content ?? it.title}</div>}
                  <span className="fd-paper-cap">{it.title}</span>
                </div>
              );
            })}
          </div>
          <div className="fd-front" style={{ transition: `transform ${dur}ms ${ease}` }}>
            <span className="fd-front-label">{label}</span>
            <span className="fd-front-hint">{open ? "点击纸张放大 · 再点文件夹合上" : "点击打开"}</span>
          </div>
        </div>
      </div>

      {zoomed !== null && items[zoomed] && createPortal(
        <div className="fd-zoom" role="dialog" aria-modal="true" aria-label={items[zoomed].title} onClick={() => setZoomed(null)}>
          <figure className="fd-zoom-card" onClick={(e) => e.stopPropagation()}>
            {items[zoomed].image ? <img src={items[zoomed].image} alt={items[zoomed].title} /> : <div className="fd-zoom-text">{items[zoomed].content ?? items[zoomed].title}</div>}
            <figcaption>
              <strong>{items[zoomed].title}</strong>
              {items[zoomed].subtitle && <span>{items[zoomed].subtitle}</span>}
              <span className="fd-zoom-actions">
                {onItemClick && items[zoomed].actionLabel && (
                  <button type="button" className="btn btn-primary btn-small" onClick={() => { const i = zoomed; setZoomed(null); onItemClick(items[i], i); }} data-testid="folder-action">{items[zoomed].actionLabel}</button>
                )}
                <button type="button" className="btn btn-small" onClick={() => setZoomed(null)}>关闭</button>
              </span>
            </figcaption>
          </figure>
        </div>,
        document.body,
      )}
    </div>
  );
}

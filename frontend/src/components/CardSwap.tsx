import { ArchiveImage } from "../components/ArchiveImage";
// 三维卡片堆叠：卡片沿斜上方依次后退；定时（或拖动 / 点击“下一张”）把最前面的卡片落下并移到最后。
import { Children, isValidElement, useCallback, useEffect, useRef, useState, type CSSProperties, type ReactElement, type ReactNode } from "react";

export interface CardSwapItem {
  title: string;
  image?: string;
  subtitle?: string;
  meta?: ReactNode;
  accent?: string;
}

export function Card({ children, className = "", style }: { children?: ReactNode; className?: string; style?: CSSProperties }) {
  return <div className={`cs-card-content ${className}`} style={style}>{children}</div>;
}

export interface CardSwapProps {
  items?: CardSwapItem[];
  children?: ReactNode;
  width?: number | string;
  height?: number | string;
  cardDistance?: number;
  verticalDistance?: number;
  depth?: number;
  skewAmount?: number;
  visibleCards?: number;
  cardRadius?: number;
  delay?: number;
  speed?: number;
  bounce?: number;
  parallax?: number;
  hoverSpread?: number;
  dim?: number;
  autoplay?: boolean;
  pauseOnHover?: boolean;
  draggable?: boolean;
  onCardClick?: (index: number) => void;
  onFrontChange?: (index: number) => void;
  className?: string;
  "aria-label"?: string;
}

export default function CardSwap({
  items, children, width = 420, height = 300, cardDistance = 60, verticalDistance = 70, depth = 90, skewAmount = 6,
  visibleCards = 4, cardRadius = 18, delay = 4000, speed = 1, bounce = 0.35, parallax = 0.5, hoverSpread = 0.12,
  dim = 0.5, autoplay = true, pauseOnHover = true, draggable = true, onCardClick, onFrontChange, className = "",
  "aria-label": ariaLabel = "卡片堆叠",
}: CardSwapProps) {
  const childList = Children.toArray(children).filter(isValidElement) as ReactElement[];
  const n = items ? items.length : childList.length;
  const [order, setOrder] = useState<number[]>(() => Array.from({ length: n }, (_, i) => i));
  const [dropping, setDropping] = useState<number | null>(null);
  const [hover, setHover] = useState(false);
  const [drag, setDrag] = useState<{ id: number; dx: number; dy: number } | null>(null);
  const [tilt, setTilt] = useState({ x: 0, y: 0 });
  const root = useRef<HTMLDivElement>(null);
  const dragStart = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const dur = Math.round(700 / Math.max(0.2, speed));

  useEffect(() => { setOrder(Array.from({ length: n }, (_, i) => i)); }, [n]);
  useEffect(() => { if (order.length) onFrontChange?.(order[0]); }, [order, onFrontChange]);

  const swap = useCallback(() => {
    if (n < 2 || dropping !== null) return;
    const front = order[0];
    setDropping(front);
    window.setTimeout(() => {
      setOrder((o) => [...o.slice(1), o[0]]);
      window.setTimeout(() => setDropping(null), 30);
    }, reduce ? 0 : dur * 0.55);
  }, [n, order, dropping, dur, reduce]);

  useEffect(() => {
    if (!autoplay || n < 2 || reduce || (pauseOnHover && hover) || drag) return;
    const t = window.setInterval(swap, Math.max(1200, delay));
    return () => window.clearInterval(t);
  }, [autoplay, n, delay, hover, pauseOnHover, swap, drag, reduce]);

  const onMove = (e: React.PointerEvent) => {
    if (parallax > 0 && e.pointerType !== "touch" && root.current) {
      const r = root.current.getBoundingClientRect();
      setTilt({ x: ((e.clientX - r.left) / r.width - 0.5) * 2, y: ((e.clientY - r.top) / r.height - 0.5) * 2 });
    }
    if (drag && dragStart.current) {
      const dx = e.clientX - dragStart.current.x, dy = e.clientY - dragStart.current.y;
      if (Math.abs(dx) + Math.abs(dy) > 5) dragStart.current.moved = true;
      setDrag({ ...drag, dx, dy });
    }
  };
  const onFrontDown = (e: React.PointerEvent, id: number) => {
    if (!draggable || id !== order[0]) return;
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    dragStart.current = { x: e.clientX, y: e.clientY, moved: false };
    setDrag({ id, dx: 0, dy: 0 });
  };
  const onFrontUp = (id: number) => {
    const moved = dragStart.current?.moved;
    const d = drag;
    dragStart.current = null;
    setDrag(null);
    if (d && Math.hypot(d.dx, d.dy) > 80) swap();
    else if (!moved && id === order[0]) onCardClick?.(id);
  };

  const ease = `cubic-bezier(.34, ${(1 + bounce * 1.6).toFixed(2)}, .64, 1)`;
  const spread = hover ? 1 + hoverSpread : 1;
  const vis = Math.max(1, Math.min(visibleCards, n));

  return (
    <div
      ref={root}
      className={`cs-root ${className}`}
      style={{ width, height, ["--cs-r" as string]: `${cardRadius}px` }}
      onPointerEnter={() => setHover(true)}
      onPointerLeave={() => { setHover(false); setTilt({ x: 0, y: 0 }); }}
      onPointerMove={onMove}
      role="region"
      aria-roledescription="carousel"
      aria-label={ariaLabel}
    >
      <div className="cs-stage" style={{ transform: `rotateX(${(-tilt.y * 6 * parallax).toFixed(2)}deg) rotateY(${(tilt.x * 8 * parallax).toFixed(2)}deg)` }}>
        {Array.from({ length: n }, (_, id) => {
          const slot = order.indexOf(id);
          const hidden = slot >= vis;
          const isDrop = dropping === id;
          const isDrag = drag?.id === id;
          const s = Math.min(slot, vis - 1);
          let tf = `translate3d(${s * cardDistance * spread}px, ${-s * verticalDistance * spread}px, ${-s * depth}px) skewY(${skewAmount}deg)`;
          if (isDrop) tf = `translate3d(0px, ${typeof height === "number" ? height * 1.1 : 320}px, 40px) skewY(${skewAmount}deg) rotate(-4deg)`;
          if (isDrag) tf = `translate3d(${drag!.dx}px, ${drag!.dy}px, 30px) skewY(${skewAmount}deg) rotate(${drag!.dx / 40}deg)`;
          const style: CSSProperties = {
            transform: tf,
            zIndex: n - slot,
            opacity: hidden ? 0 : isDrop ? 0 : 1,
            transition: isDrag ? "none" : `transform ${dur}ms ${ease}, opacity ${dur * 0.6}ms ease, filter ${dur}ms ease`,
            filter: slot === 0 ? "none" : `brightness(${(1 - dim * Math.min(1, s / Math.max(1, vis - 1)) * 0.6).toFixed(3)})`,
            pointerEvents: slot === 0 ? "auto" : "none",
            ["--cs-accent" as string]: items?.[id]?.accent ?? "#8E9AAF",
          };
          const it = items?.[id];
          return (
            <div
              key={id}
              className={`cs-card ${slot === 0 ? "is-front" : ""}`}
              style={style}
              aria-hidden={slot !== 0}
              onPointerDown={(e) => onFrontDown(e, id)}
              onPointerUp={() => onFrontUp(id)}
              onPointerCancel={() => { dragStart.current = null; setDrag(null); }}
              data-testid={slot === 0 ? "cardswap-front" : undefined}
            >
              {it ? (
                <>
                  {it.image && <ArchiveImage src={it.image} alt={it.title} draggable={false} />}
                  <div className="cs-info">
                    <strong>{it.title}</strong>
                    {it.subtitle && <span>{it.subtitle}</span>}
                    {it.meta && <span className="cs-meta">{it.meta}</span>}
                  </div>
                </>
              ) : childList[id]}
            </div>
          );
        })}
      </div>
      {n > 1 && (
        <button type="button" className="cs-next" onClick={swap} aria-label="下一张" data-testid="cardswap-next">换一张 →</button>
      )}
    </div>
  );
}

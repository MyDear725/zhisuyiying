// 无限球面菜单：图块分布在可拖动旋转的球面上；松手后吸附到最近的图块并拉近聚焦，点击图块即可聚焦该项。
// Canvas 2D 实现（不依赖 WebGL），支持鼠标、触屏与键盘（← → / Enter）。
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

export interface InfiniteItem {
  image: string;
  title: string;
  description?: string;
  link?: string;
  badge?: string;
  /** 额外内容（显示在信息面板中）。 */
  extra?: ReactNode;
  actionLabel?: string;
}

export interface InfiniteMenuProps {
  items: InfiniteItem[];
  count?: number;
  tileSize?: number;
  roundness?: number;
  zoom?: number;
  pullBack?: number;
  stretch?: number;
  inertia?: number;
  /** 空闲多少秒后自动聚焦下一项；0 关闭。 */
  autoplay?: number;
  grayscale?: boolean;
  dim?: number;
  intro?: boolean;
  showInfo?: boolean;
  theme?: "dark" | "light";
  accentColor?: string;
  onActivate?: (item: InfiniteItem, index: number) => void;
  onActiveChange?: (index: number) => void;
  /** 外部请求聚焦某一项（k 变化即触发）。 */
  focusRequest?: { i: number; k: number } | null;
  className?: string;
}

type V3 = [number, number, number];
type Q = [number, number, number, number]; // w, x, y, z

const qMul = (a: Q, b: Q): Q => [
  a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
  a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
  a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1],
  a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0],
];
const qAxis = (ax: V3, ang: number): Q => {
  const l = Math.hypot(ax[0], ax[1], ax[2]) || 1;
  const s = Math.sin(ang / 2) / l;
  return [Math.cos(ang / 2), ax[0] * s, ax[1] * s, ax[2] * s];
};
const qNorm = (q: Q): Q => { const l = Math.hypot(...q) || 1; return [q[0] / l, q[1] / l, q[2] / l, q[3] / l]; };
const qRot = (q: Q, v: V3): V3 => {
  const [w, x, y, z] = q;
  const ix = w * v[0] + y * v[2] - z * v[1], iy = w * v[1] + z * v[0] - x * v[2];
  const iz = w * v[2] + x * v[1] - y * v[0], iw = -x * v[0] - y * v[1] - z * v[2];
  return [ix * w + iw * -x + iy * -z - iz * -y, iy * w + iw * -y + iz * -x - ix * -z, iz * w + iw * -z + ix * -y - iy * -x];
};

function fibonacci(n: number): V3[] {
  const pts: V3[] = [];
  const g = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < n; i++) {
    const y = 1 - (i / (n - 1)) * 2;
    const r = Math.sqrt(1 - y * y);
    pts.push([Math.cos(g * i) * r, y, Math.sin(g * i) * r]);
  }
  return pts;
}

interface Tex { color: HTMLCanvasElement | HTMLImageElement; gray: HTMLCanvasElement | HTMLImageElement }

function toGray(img: HTMLImageElement): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = img.naturalWidth || 256;
  c.height = img.naturalHeight || 256;
  const ctx = c.getContext("2d")!;
  ctx.drawImage(img, 0, 0, c.width, c.height);
  try {
    const d = ctx.getImageData(0, 0, c.width, c.height);
    for (let i = 0; i < d.data.length; i += 4) {
      const v = 0.299 * d.data[i] + 0.587 * d.data[i + 1] + 0.114 * d.data[i + 2];
      d.data[i] = d.data[i + 1] = d.data[i + 2] = v;
    }
    ctx.putImageData(d, 0, 0);
  } catch { /* 跨域图片无法读取像素时保留原图 */ }
  return c;
}

export default function InfiniteMenu({
  items, count = 160, tileSize = 0.63, roundness = 0.2, zoom = 1.65, pullBack = 1, stretch = 0.6, inertia = 0.6,
  autoplay = 3, grayscale = true, dim = 0.5, intro = true, showInfo = true, theme = "dark", accentColor = "#ffffff",
  onActivate, onActiveChange, focusRequest, className = "",
}: InfiniteMenuProps) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const texs = useRef<(Tex | null)[]>([]);
  const [active, setActive] = useState(0);
  const [moving, setMoving] = useState(false);
  const movingRef = useRef(false);
  const st = useRef({
    q: qAxis([1, 0.3, 0], 0.4) as Q, vel: [0, 0] as [number, number], drag: false, lastX: 0, lastY: 0, downX: 0, downY: 0,
    moved: 0, cam: intro ? 0.25 : 1, target: -1, snapping: false, lastInteract: performance.now(), raf: 0, t0: 0,
    w: 0, h: 0, dpr: 1, activeIdx: 0, pointers: 0,
  });
  const pts = useRef<V3[]>(fibonacci(Math.max(items.length, count)));
  const itemsRef = useRef(items);
  itemsRef.current = items;
  const cbRef = useRef({ onActivate, onActiveChange });
  cbRef.current = { onActivate, onActiveChange };

  useEffect(() => { pts.current = fibonacci(Math.max(items.length, count)); }, [count, items.length]);

  // 纹理加载（彩色 + 灰度），按图片地址缓存，重复渲染不会重新解码
  const cache = useRef(new Map<string, Tex>());
  const srcKey = items.map((it) => it.image).join("|");
  useEffect(() => {
    let alive = true;
    texs.current = items.map((it) => (it.image ? cache.current.get(it.image) ?? null : null));
    items.forEach((it, i) => {
      if (!it.image || cache.current.has(it.image)) return;
      const img = new Image();
      img.decoding = "async";
      img.onload = () => {
        const t = { color: img, gray: grayscale ? toGray(img) : img };
        cache.current.set(it.image, t);
        if (alive) texs.current[i] = t;
      };
      img.src = it.image;
    });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [srcKey, grayscale]);

  const itemOf = (pi: number) => pi % Math.max(1, itemsRef.current.length);

  /** 当前旋转下最靠近正前方的点。 */
  const nearest = useCallback(() => {
    const s = st.current;
    let best = 0, bz = -2;
    pts.current.forEach((p, i) => { const z = qRot(s.q, p)[2]; if (z > bz) { bz = z; best = i; } });
    return best;
  }, []);

  /** 让第 k 个物品的某个副本转到正前方（选择离当前视角最近的副本）。 */
  const focusItem = useCallback((k: number) => {
    const s = st.current;
    const n = itemsRef.current.length;
    if (!n) return;
    let best = -1, bz = -2;
    pts.current.forEach((p, i) => { if (i % n === ((k % n) + n) % n) { const z = qRot(s.q, p)[2]; if (z > bz) { bz = z; best = i; } } });
    s.target = best;
    s.snapping = true;
    s.vel = [0, 0];
    s.lastInteract = performance.now();
  }, []);

  useEffect(() => {
    if (focusRequest && focusRequest.i >= 0) focusItem(focusRequest.i);
  }, [focusRequest, focusItem]);

  useEffect(() => {
    const cv = canvas.current!, wr = wrap.current!;
    const ctx = cv.getContext("2d")!;
    const s = st.current;
    const resize = () => {
      const r = wr.getBoundingClientRect();
      s.dpr = Math.min(2, window.devicePixelRatio || 1);
      s.w = r.width; s.h = r.height;
      cv.width = Math.round(r.width * s.dpr); cv.height = Math.round(r.height * s.dpr);
      cv.style.width = `${r.width}px`; cv.style.height = `${r.height}px`;
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(wr);
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduce) s.cam = 1;
    let lastFrame: number | undefined;
    let wasMoving = movingRef.current; // 动画循环重启（如主题色变化）时沿用当前状态，避免信息面板卡在隐藏

    const frame = (now: number) => {
      // 首次回调的帧时间可能早于 effect 执行时间，只用相邻的动画帧计算步长。
      const dt = Math.min(0.05, (now - (lastFrame ?? now)) / 1000);
      lastFrame = now;
      const n = itemsRef.current.length;
      // 惯性
      if (!s.drag && !s.snapping) {
        const sp = Math.hypot(s.vel[0], s.vel[1]);
        if (sp > 0.02) {
          s.q = qNorm(qMul(qAxis([s.vel[1], s.vel[0], 0], sp * dt), s.q));
          const decay = Math.pow(0.02 + 0.9 * inertia * 0.98, dt * 6);
          s.vel = [s.vel[0] * decay, s.vel[1] * decay];
        } else if (n) {
          s.target = nearest();
          s.snapping = true;
        }
      }
      // 吸附：把目标点旋转到 (0,0,1)
      if (s.snapping && s.target >= 0 && !s.drag) {
        const v = qRot(s.q, pts.current[s.target]);
        const dot = Math.max(-1, Math.min(1, v[2]));
        const ang = Math.acos(dot);
        if (ang > 0.002) {
          const ax: V3 = [v[1], -v[0], 0]; // v × z：把 v 转向正前方
          s.q = qNorm(qMul(qAxis(ax, ang * Math.min(1, dt * 7)), s.q));
        } else {
          s.snapping = false;
          s.vel = [0, 0];
        }
      }
      // 自动播放
      if (autoplay > 0 && !s.drag && !s.snapping && n > 1 && now - s.lastInteract > autoplay * 1000 && !reduce) {
        s.lastInteract = now;
        focusItem(itemOf(s.activeIdx) + 1);
      }
      const speed = Math.hypot(s.vel[0], s.vel[1]);
      const isMoving = s.drag || speed > 0.15;
      // 相机：拖动时拉远，静止时拉近
      const camTarget = isMoving ? 1 / (1 + 0.35 * pullBack) : zoom / 1.65;
      s.cam += (camTarget - s.cam) * Math.min(1, dt * (intro && now - s.t0 < 1400 ? 2.2 : 5));
      if (isMoving !== wasMoving) { wasMoving = isMoving; movingRef.current = isMoving; setMoving(isMoving); }

      const ai = nearest();
      if (itemOf(ai) !== itemOf(s.activeIdx) || ai !== s.activeIdx) {
        const prevItem = itemOf(s.activeIdx);
        s.activeIdx = ai;
        if (itemOf(ai) !== prevItem) { setActive(itemOf(ai)); cbRef.current.onActiveChange?.(itemOf(ai)); }
      }
      draw(ctx, speed);
      s.raf = requestAnimationFrame(frame);
    };

    const draw = (c: CanvasRenderingContext2D, speed: number) => {
      const { w, h, dpr } = s;
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
      c.clearRect(0, 0, w, h);
      const R = Math.min(w, h) * 0.46 * s.cam * 1.65;
      const camD = 2.4;
      const N = pts.current.length;
      const spacing = Math.sqrt((4 * Math.PI) / N);
      const side = R * spacing * tileSize * 1.05;
      const proj = pts.current.map((p, i) => ({ i, v: qRot(s.q, p) })).filter((o) => o.v[2] > -0.15);
      proj.sort((a, b) => a.v[2] - b.v[2]);
      const n = itemsRef.current.length;
      const activeItem = itemOf(s.activeIdx);
      const st2 = Math.min(1.6, speed * stretch * 0.35);
      const vx = s.vel[0], vy = s.vel[1];
      const vl = Math.hypot(vx, vy) || 1;
      for (const o of proj) {
        const [x, y, z] = o.v;
        const persp = camD / (camD - z);
        const cx = w / 2 + x * R * persp;
        const cy = h / 2 - y * R * persp;
        const face = Math.max(0, z);
        let size = side * persp * (0.55 + 0.45 * face);
        const k = n ? o.i % n : 0;
        const isActive = o.i === s.activeIdx;
        if (isActive && !s.drag) size *= 1 + 0.18 * Math.max(0, (s.cam - 0.8) / 0.4);
        const alpha = Math.max(0, Math.min(1, (z + 0.15) / 0.45));
        const sx = 1 + st2 * Math.abs(vx / vl), sy = 1 + st2 * Math.abs(vy / vl);
        const tw = size * sx, th = size * sy;
        const tex = texs.current[k];
        c.save();
        c.globalAlpha = alpha * (k === activeItem ? 1 : 1 - dim * 0.75);
        const r = Math.min(tw, th) * roundness;
        c.beginPath();
        if (c.roundRect) c.roundRect(cx - tw / 2, cy - th / 2, tw, th, r);
        else c.rect(cx - tw / 2, cy - th / 2, tw, th);
        c.closePath();
        c.clip();
        if (tex) {
          const img = grayscale && k !== activeItem ? tex.gray : tex.color;
          const iw = (img as HTMLImageElement).naturalWidth || (img as HTMLCanvasElement).width;
          const ih = (img as HTMLImageElement).naturalHeight || (img as HTMLCanvasElement).height;
          const sc = Math.max(tw / iw, th / ih);
          c.drawImage(img, cx - (iw * sc) / 2, cy - (ih * sc) / 2, iw * sc, ih * sc);
        } else {
          c.fillStyle = theme === "dark" ? "#2a2a30" : "#d9d2c8";
          c.fillRect(cx - tw / 2, cy - th / 2, tw, th);
        }
        c.restore();
        if (isActive && !s.drag) {
          c.save();
          c.globalAlpha = alpha;
          c.strokeStyle = accentColor;
          c.lineWidth = 2.5;
          c.beginPath();
          if (c.roundRect) c.roundRect(cx - tw / 2 - 4, cy - th / 2 - 4, tw + 8, th + 8, r + 4);
          c.stroke();
          c.restore();
        }
      }
    };

    s.t0 = performance.now();
    s.raf = requestAnimationFrame(frame);
    return () => { cancelAnimationFrame(s.raf); ro.disconnect(); };
  }, [autoplay, dim, grayscale, inertia, intro, nearest, focusItem, pullBack, roundness, stretch, theme, tileSize, zoom, accentColor]);

  // ---------- 指针交互
  const onDown = (e: React.PointerEvent) => {
    const s = st.current;
    (e.target as Element).setPointerCapture?.(e.pointerId);
    s.drag = true; s.snapping = false; s.moved = 0;
    s.lastX = s.downX = e.clientX; s.lastY = s.downY = e.clientY;
    s.vel = [0, 0];
    s.lastInteract = performance.now();
  };
  const onMove = (e: React.PointerEvent) => {
    const s = st.current;
    if (!s.drag) return;
    const dx = e.clientX - s.lastX, dy = e.clientY - s.lastY;
    s.lastX = e.clientX; s.lastY = e.clientY;
    s.moved += Math.abs(dx) + Math.abs(dy);
    const R = Math.min(s.w, s.h) * 0.46;
    const ax: V3 = [dy, dx, 0];
    const ang = Math.hypot(dx, dy) / R;
    if (ang > 0) s.q = qNorm(qMul(qAxis(ax, ang), s.q));
    // 角速度（弧度/秒）的平滑估计
    s.vel = [s.vel[0] * 0.5 + (dx / R) * 60 * 0.5, s.vel[1] * 0.5 + (dy / R) * 60 * 0.5];
    s.lastInteract = performance.now();
  };
  const onUp = (e: React.PointerEvent) => {
    const s = st.current;
    if (!s.drag) return;
    s.drag = false;
    s.lastInteract = performance.now();
    if (s.moved < 6) {
      // 点击：命中测试，聚焦被点中的图块；若点中的就是当前项则激活
      const r = wrap.current!.getBoundingClientRect();
      const px = e.clientX - r.left, py = e.clientY - r.top;
      const R = Math.min(s.w, s.h) * 0.46 * s.cam * 1.65, camD = 2.4;
      const N = pts.current.length, side = R * Math.sqrt((4 * Math.PI) / N) * tileSize * 1.05;
      let hit = -1, hz = -2;
      pts.current.forEach((p, i) => {
        const v = qRot(s.q, p);
        if (v[2] < 0) return;
        const persp = camD / (camD - v[2]);
        const cx = s.w / 2 + v[0] * R * persp, cy = s.h / 2 - v[1] * R * persp;
        const half = (side * persp * (0.55 + 0.45 * v[2])) / 2;
        if (Math.abs(px - cx) <= half && Math.abs(py - cy) <= half && v[2] > hz) { hz = v[2]; hit = i; }
      });
      if (hit >= 0) {
        const k = itemOf(hit);
        if (hit === s.activeIdx && !s.snapping) cbRef.current.onActivate?.(itemsRef.current[k], k);
        else { s.target = hit; s.snapping = true; s.vel = [0, 0]; }
      }
      s.vel = [0, 0];
    }
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); focusItem(active + 1); }
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); focusItem(active - 1 + items.length); }
    else if (e.key === "Enter" && items[active]) onActivate?.(items[active], active);
  };

  const cur = items[active];
  return (
    <div ref={wrap} className={`imenu imenu-${theme} ${moving ? "is-moving" : ""} ${className}`} style={{ ["--im-accent" as string]: accentColor }}>
      <canvas
        ref={canvas}
        className="imenu-canvas"
        tabIndex={0}
        role="listbox"
        aria-label="可拖动旋转的球面菜单：拖动浏览，点击图块聚焦，再次点击或按回车进入；方向键切换"
        aria-activedescendant={`imenu-opt-${active}`}
        data-active={active}
        onPointerDown={onDown}
        onPointerMove={onMove}
        onPointerUp={onUp}
        onPointerCancel={onUp}
        onKeyDown={onKey}
      />
      <ul className="sr-only">
        {items.map((it, i) => (
          <li key={i} id={`imenu-opt-${i}`} role="option" aria-selected={i === active}>
            <button type="button" onClick={() => focusItem(i)} data-testid={`imenu-focus-${i}`}>{it.title}</button>
          </li>
        ))}
      </ul>
      {showInfo && cur && (
        <div className={`imenu-info ${moving ? "is-hidden" : ""}`} aria-live="polite">
          {cur.badge && <span className="imenu-badge">{cur.badge}</span>}
          <h3 className="imenu-title" data-testid="imenu-title">{cur.title}</h3>
          {cur.description && <p className="imenu-desc">{cur.description}</p>}
          {cur.extra}
          <div className="imenu-actions">
            <button type="button" className="imenu-nav" onClick={() => focusItem(active - 1 + items.length)} aria-label="上一项">‹</button>
            <button type="button" className="imenu-go" onClick={() => onActivate?.(cur, active)} data-testid="imenu-go">{cur.actionLabel ?? "进入"} →</button>
            <button type="button" className="imenu-nav" onClick={() => focusItem(active + 1)} aria-label="下一项">›</button>
          </div>
        </div>
      )}
    </div>
  );
}

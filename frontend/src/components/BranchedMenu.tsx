// 分支树形目录：分组标题 + 由主干分出的弧形连接线，展开时逐条“生长”，折叠时收回。
import { HugeiconsIcon, type IconSvgElement } from "@hugeicons/react";
import { useEffect, useState, type CSSProperties, type MouseEvent } from "react";

export interface BranchedLeaf {
  value: string;
  label: string;
  icon?: IconSvgElement;
  /** 渲染为真实链接（可新标签打开、可被读屏识别为 link）。 */
  href?: string;
  badge?: string | number;
}
export interface BranchedGroup {
  label: string;
  icon?: IconSvgElement;
  children: BranchedLeaf[];
}

export interface BranchedMenuProps {
  items: BranchedGroup[];
  defaultOpen?: number[];
  defaultActive?: string;
  /** 受控模式：当前激活项（例如由路由推导）。 */
  active?: string;
  onSelect?: (value: string, item: BranchedLeaf) => void;
  color?: string;
  accentColor?: string;
  lineColor?: string;
  width?: number | string;
  rowHeight?: number;
  indent?: number;
  trunk?: number;
  radius?: number;
  lineWidth?: number;
  fontSize?: number;
  drawDuration?: number;
  foldDuration?: number;
  className?: string;
  "aria-label"?: string;
}

const CHEVRON = "M6 4l4 4-4 4";

export default function BranchedMenu({
  items, defaultOpen = [0], defaultActive, active, onSelect,
  color = "#f5f5f5", accentColor = "#f5f5f5", lineColor = "#3f3f46",
  width = 240, rowHeight = 36, indent = 40, trunk = 14, radius = 10, lineWidth = 1.5, fontSize = 14,
  drawDuration = 400, foldDuration = 300, className = "", "aria-label": ariaLabel = "目录",
}: BranchedMenuProps) {
  const [open, setOpen] = useState<Set<number>>(() => new Set(defaultOpen));
  const [innerActive, setInnerActive] = useState<string | undefined>(defaultActive);
  const current = active ?? innerActive;

  // 当前激活项所在分组自动展开（例如通过页面内链接跳转时）。
  useEffect(() => {
    if (!current) return;
    const gi = items.findIndex((g) => g.children.some((c) => c.value === current));
    if (gi >= 0) setOpen((s) => (s.has(gi) ? s : new Set(s).add(gi)));
  }, [current, items]);

  const toggle = (i: number) => setOpen((s) => {
    const n = new Set(s);
    if (n.has(i)) n.delete(i); else n.add(i);
    return n;
  });

  const select = (e: MouseEvent, leaf: BranchedLeaf) => {
    if (leaf.href && (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0)) return; // 保留浏览器默认行为
    e.preventDefault();
    if (active === undefined) setInnerActive(leaf.value);
    onSelect?.(leaf.value, leaf);
  };

  const vars = {
    "--bm-color": color, "--bm-accent": accentColor, "--bm-line": lineColor,
    "--bm-row": `${rowHeight}px`, "--bm-indent": `${indent}px`, "--bm-trunk": `${trunk}px`,
    "--bm-font": `${fontSize}px`, width,
  } as CSSProperties;

  return (
    <nav className={`bm ${className}`} style={vars} aria-label={ariaLabel}>
      {items.map((g, gi) => {
        const isOpen = open.has(gi);
        const n = g.children.length;
        const h = n * rowHeight;
        const dur = isOpen ? drawDuration : foldDuration;
        const activeIdx = g.children.findIndex((c) => c.value === current);
        const id = `bm-group-${gi}`;
        return (
          <div key={g.label} className={`bm-group ${isOpen ? "is-open" : ""}`}>
            <button type="button" className="bm-head" aria-expanded={isOpen} aria-controls={id} onClick={() => toggle(gi)}>
              <span className="bm-head-mark" aria-hidden>
                {g.icon
                  ? <HugeiconsIcon icon={g.icon} size={16} strokeWidth={1.6} />
                  : <svg viewBox="0 0 16 16" width="14" height="14" className="bm-chev"><path d={CHEVRON} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>}
              </span>
              <span className="bm-head-label">{g.label}</span>
              {g.icon && <svg viewBox="0 0 16 16" width="12" height="12" className="bm-chev bm-chev-end" aria-hidden><path d={CHEVRON} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>}
            </button>
            <div
              id={id}
              className="bm-children"
              style={{ height: isOpen ? h : 0, transition: `height ${dur}ms cubic-bezier(.4,0,.2,1)` }}
              aria-hidden={!isOpen}
            >
              <svg className="bm-lines" width={indent} height={h} viewBox={`0 0 ${indent} ${h}`} aria-hidden>
                {g.children.map((c, i) => {
                  const cy = i * rowHeight + rowHeight / 2;
                  const r = Math.min(radius, rowHeight / 2, indent - trunk - 4);
                  const d = `M ${trunk} 0 V ${cy - r} Q ${trunk} ${cy} ${trunk + r} ${cy} H ${indent - 8}`;
                  const delay = isOpen ? (i * drawDuration) / (n * 2.5) : ((n - 1 - i) * foldDuration) / (n * 3);
                  const st: CSSProperties = {
                    strokeDashoffset: isOpen ? 0 : 1,
                    transition: `stroke-dashoffset ${dur}ms cubic-bezier(.4,0,.2,1) ${delay}ms, stroke ${200}ms`,
                  };
                  return (
                    <path key={c.value} d={d} pathLength={1} strokeDasharray="1 1" fill="none"
                      stroke={i === activeIdx ? accentColor : lineColor} strokeWidth={lineWidth} strokeLinecap="round"
                      className={i === activeIdx ? "bm-line-active" : undefined} style={st} />
                  );
                })}
              </svg>
              <ul className="bm-list">
                {g.children.map((c, i) => {
                  const isActive = c.value === current;
                  const content = (
                    <>
                      {c.icon && <HugeiconsIcon icon={c.icon} size={16} strokeWidth={1.6} className="bm-icon" />}
                      <span className="bm-label">{c.label}</span>
                      {c.badge !== undefined && <span className="bm-badge">{c.badge}</span>}
                    </>
                  );
                  const itemStyle: CSSProperties = {
                    opacity: isOpen ? 1 : 0,
                    transform: isOpen ? "none" : "translateX(-6px)",
                    transition: `opacity ${dur * 0.8}ms ease ${isOpen ? (i * drawDuration) / (n * 2.5) + drawDuration * 0.25 : 0}ms, transform ${dur}ms ease, background-color 150ms, color 150ms`,
                  };
                  return (
                    <li key={c.value}>
                      {c.href
                        ? <a href={c.href} className={`bm-item ${isActive ? "is-active" : ""}`} aria-current={isActive ? "page" : undefined}
                            onClick={(e) => select(e, c)} tabIndex={isOpen ? 0 : -1} style={itemStyle}>{content}</a>
                        : <button type="button" className={`bm-item ${isActive ? "is-active" : ""}`} aria-current={isActive ? "true" : undefined}
                            onClick={(e) => select(e, c)} tabIndex={isOpen ? 0 : -1} style={itemStyle}>{content}</button>}
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        );
      })}
    </nav>
  );
}

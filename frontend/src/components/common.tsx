// 通用小组件
import { useEffect, useState, type ReactNode } from "react";
import { ApiError } from "../lib/api";

export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    fn()
      .then((d) => alive && setData(d))
      .catch((e: unknown) => alive && setError(e instanceof ApiError || e instanceof Error ? e.message : String(e)))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { data, error, loading, reload: () => setTick((t) => t + 1), setData };
}

export function Loading({ text = "加载中…" }: { text?: string }) {
  return <div className="state state-loading" role="status"><span className="spinner" />{text}</div>;
}

export function ErrorBox({ error, onRetry }: { error: string; onRetry?: () => void }) {
  return (
    <div className="state state-error" role="alert">
      <strong>出错了：</strong>{error}
      {onRetry && <button className="btn btn-small" onClick={onRetry}>重试</button>}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="state state-empty"><div className="empty-title">{title}</div>{children}</div>;
}

export function fmtDice(d: number | null | undefined) {
  return d === null || d === undefined ? "—" : d.toFixed(2);
}

export function fmtTime(iso: string | null | undefined) {
  if (!iso) return "—";
  const d = new Date(iso);
  return `${d.getMonth() + 1}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export const HINT_ZH = ["", "提示一", "提示二", "提示三"];

export function AssistTag({ level }: { level: number }) {
  return level > 0
    ? <span className="tag tag-warn">辅助作答（最高{HINT_ZH[level]}）</span>
    : <span className="tag tag-ok">自主作答</span>;
}

export function ModeTag({ mode }: { mode: string }) {
  return mode === "exam" ? <span className="tag tag-exam">测验</span> : <span className="tag tag-practice">练习</span>;
}

export function Disclaimer() {
  return <p className="disclaimer">本软件为教学辅助工具，所有分数仅反映轮廓与数据集标准标注的一致性，不提供临床诊断结论。</p>;
}

/** 切片索引所沿的坐标轴（RAS）：矢状面 x、冠状面 y、轴状面 z。 */
export function axisOf(plane: string): string {
  return plane === "axial" ? "z" : plane === "coronal" ? "y" : "x";
}

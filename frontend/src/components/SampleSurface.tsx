import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { datasetPath, type PrivateSample } from "../lib/privateDatasets";
import { createSurfaceRenderer, initialView, readSurface, type SurfaceModel, type SurfaceResponse, type SurfaceSource } from "../lib/sampleSurface";
import { labelColor } from "../lib/volumeLabels";
import { ErrorBox, Loading } from "./common";
import "./SampleSurface.css";

interface Props {
  taskId: string;
  sample: PrivateSample;
  versions: (number | string)[];
  labels: Record<string, string>;
}

export function SampleSurface({ taskId, sample, versions, labels }: Props) {
  const [open, setOpen] = useState(false);
  const versionIds = [...new Set([sample.label_version_id, ...versions].map(Number).filter(id => Number.isSafeInteger(id) && id > 0))];
  const [choice, setChoice] = useState<string>();
  const selection = choice ?? (sample.has_reference ? "reference" : versionIds.length ? "version:" + versionIds[0] : "image");
  const source: SurfaceSource = selection.startsWith("version:") ? "version" : selection === "reference" ? "reference" : "image";
  const [level, setLevel] = useState(25);
  const query = new URLSearchParams({ source });
  if (source === "version") query.set("version_id", selection.slice(8));
  if (source === "image") query.set("level", String(level));
  const url = datasetPath(taskId) + "/samples/" + encodeURIComponent(sample.case_id) + "/surface?" + query;
  return <section className="panel sample-surface" aria-label="样本 3D 模型">
    <div className="surface-heading">
      <div><h2>三维表面模型</h2><p className="muted small">{source === "image"
        ? "按影像灰度阈值提取近似轮廓。" : source === "reference" ? "按参考标签重建各类别的分割表面。" : "按所选标注版本重建各类别的分割表面。"}</p></div>
      <div className="surface-actions">
        <label>模型来源
          <select aria-label="3D 模型来源" value={selection} onChange={e => setChoice(e.target.value)}>
            <option value="image">原始影像（灰度）</option>
            {sample.has_reference && <option value="reference">参考标签（GT）</option>}
            {versionIds.map(id => <option key={id} value={"version:" + id}>标注版本 #{id}</option>)}
          </select>
        </label>
        <button type="button" className={"btn " + (open ? "btn-ghost" : "btn-primary")} aria-expanded={open}
          onClick={() => setOpen(value => !value)}>{open ? "收起 3D 模型" : "生成 3D 模型"}</button>
      </div>
    </div>
    {open && <>
      {source === "image" && <label className="surface-threshold">灰度阈值
        <input type="range" min={0} max={100} step={1} value={level} aria-label="灰度阈值"
          aria-valuetext={level + "%"} onChange={e => setLevel(Number(e.target.value))} /><span>{level}%</span>
      </label>}
      <SurfaceResult key={selection} url={url} source={source} labels={labels} />
    </>}
  </section>;
}

function SurfaceResult({ url, source, labels }: { url: string; source: SurfaceSource; labels: Props["labels"] }) {
  const [result, setResult] = useState<{ url: string; model: SurfaceModel; level?: number | null }>();
  const [failure, setFailure] = useState<{ url: string; error: string }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(async () => {
      try {
        const response = await api.get<SurfaceResponse>(url, controller.signal);
        if (!controller.signal.aborted) setResult({ url, model: readSurface(response, source), level: response.level });
      } catch (e) {
        if (!controller.signal.aborted) setFailure({ url, error: e instanceof Error ? e.message : "无法生成模型。" });
      }
    }, source === "image" ? 250 : 0);
    setFailure(undefined);
    return () => { clearTimeout(timeout); controller.abort(); };
  }, [url, source, attempt]);
  if (failure?.url === url) return <ErrorBox error={failure.error} onRetry={() => setAttempt(n => n + 1)} />;
  if (!result) return <Loading text="正在生成 3D 模型…" />;
  const pending = result.url !== url;
  return <div aria-busy={pending}>
    {pending && <p className="small muted" role="status">正在更新模型{result.level != null && "，当前显示阈值 " + result.level + "%"}…</p>}
    {result.model.meshes.length > 0
      ? <SurfaceCanvas model={result.model} source={source} labels={labels} />
      : !pending && <p role="status" className="surface-empty">{source === "image" ? "当前灰度阈值没有可显示的表面，请调整阈值。" : "此来源尚无可显示的前景标签。"}</p>}
  </div>;
}

function SurfaceCanvas({ model, source, labels }: { model: SurfaceModel; source: SurfaceSource; labels: Props["labels"] }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ x: number; y: number; id: number }>();
  const [view, setView] = useState(initialView);
  const [selected, setSelected] = useState<number | null>(null);
  const [error, setError] = useState("");
  const draw = useRef<ReturnType<typeof createSurfaceRenderer>>();
  const latest = useRef({ model, view, selected });
  latest.current = { model, view, selected };
  const frame = useRef(0);
  const repaint = useCallback(() => {
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const state = latest.current;
      draw.current?.(state.model, state.view, state.selected);
    });
  }, []);
  const zoom = useCallback((factor: number) => {
    setView(v => ({ ...v, zoom: Math.max(0.25, Math.min(8, v.zoom * factor)) }));
  }, []);
  function rotate(dx: number, dy: number) {
    setView(v => ({ ...v, yaw: v.yaw + dx, pitch: Math.max(-Math.PI / 2, Math.min(Math.PI / 2, v.pitch + dy)) }));
  }
  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    try { draw.current = createSurfaceRenderer(el); }
    catch (e) { setError(e instanceof Error ? e.message : "浏览器无法绘制模型。"); return; }
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      if (e.deltaY) zoom(e.deltaY < 0 ? 1.1 : 1 / 1.1);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    const observer = new ResizeObserver(repaint);
    observer.observe(el);
    repaint();
    return () => {
      el.removeEventListener("wheel", wheel);
      observer.disconnect();
      cancelAnimationFrame(frame.current);
      frame.current = 0;
      draw.current = undefined;
    };
  }, [repaint, zoom]);
  useEffect(repaint, [model, view, selected, repaint]);
  const focusColor = selected !== null ? labelColor(selected).slice(0, 3).join(",") : null;
  return <div className="surface-viewer">
    {error ? <p role="alert">{error}</p> : <>
      <canvas ref={canvas} tabIndex={0} data-testid="sample-surface-canvas" aria-label="可旋转的三维表面模型"
        onPointerDown={e => {
          if (e.button !== 0 || !e.isPrimary) return;
          e.currentTarget.focus({ preventScroll: true });
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, y: e.clientY, id: e.pointerId };
        }}
        onPointerMove={e => {
          if (drag.current?.id !== e.pointerId) return;
          rotate((e.clientX - drag.current.x) * 0.009, (e.clientY - drag.current.y) * 0.009);
          drag.current = { x: e.clientX, y: e.clientY, id: e.pointerId };
        }}
        onLostPointerCapture={e => { if (drag.current?.id === e.pointerId) drag.current = undefined; }}
        onKeyDown={e => {
          switch (e.key) {
            case "ArrowLeft": rotate(-0.15, 0); break;
            case "ArrowRight": rotate(0.15, 0); break;
            case "ArrowUp": rotate(0, -0.15); break;
            case "ArrowDown": rotate(0, 0.15); break;
            case "+": case "=": zoom(1.2); break;
            case "-": zoom(1 / 1.2); break;
            case "Home": setView(initialView); break;
            default: return;
          }
          e.preventDefault();
        }}>三维模型画布</canvas>
      <div className="surface-controls">
        {source !== "image" && <label className="surface-label-select">
          {focusColor && <i aria-hidden="true" style={{ background: "rgb(" + focusColor + ")" }} />}
          显示标签<select aria-label="显示标签" value={selected ?? "all"}
            onChange={e => setSelected(e.target.value === "all" ? null : Number(e.target.value))}>
            <option value="all">全部标签</option>
            {model.meshes.map(mesh => <option key={mesh.label} value={mesh.label}>{mesh.label} · {labels[mesh.label] ?? "未命名标签"}</option>)}
          </select></label>}
        <div className="surface-zoom" role="group" aria-label="模型视角">
          <button type="button" className="btn btn-small" disabled={view.zoom <= 0.25} aria-label="缩小模型" onClick={() => zoom(1 / 1.25)}>−</button>
          <output aria-label="模型缩放比例">{Math.round(view.zoom * 100)}%</output>
          <button type="button" className="btn btn-small" disabled={view.zoom >= 8} aria-label="放大模型" onClick={() => zoom(1.25)}>＋</button>
          <button type="button" className="btn btn-small" onClick={() => setView(initialView)}>重置视角</button>
        </div>
      </div>
      <p className="small muted surface-hint">拖动或使用方向键旋转，滚轮缩放。标尺以毫米为单位。</p>
    </>}
  </div>;
}

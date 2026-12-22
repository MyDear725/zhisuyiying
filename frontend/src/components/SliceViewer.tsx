// 交互式切片查看/勾画组件
// view.scale 是每列占用的 CSS 像素。每行占用 scale × (行间距/列间距)。
// 影像、叠加和指针命中都使用原生体素坐标。
import { forwardRef, useCallback, useContext, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef } from "react";
import { LinkedSliceContext } from "../lib/linkedSlices";
import { sliceDisplay } from "../lib/sliceDisplay";
import type { Orientation } from "../lib/api";
import { fillContour, paintDisk, paintLine } from "../lib/mask";
import { COLORS, grayCanvas, labelCanvas, strokeContour, type GrayImage, type RGBA, type WindowLevel } from "../lib/render";

export type Tool = "brush" | "eraser" | "contour" | "pan" | "box" | "point";

export interface Overlay {
  labels: Uint8Array;               // 类别图
  palette: Record<number, RGBA>;    // 填充颜色
  contour?: { value: number; color: string }[]; // 需要描边的类别（>= value 视为前景时传 value=-1 表示任意非零）
}

export interface SliceViewerHandle {
  fit: () => void;
  actualSize: () => void;
  zoomBy: (f: number) => void;
}

interface Props {
  image: (GrayImage & { case_id: string }) | null;
  pixelAspect?: number;             // 原生像素的物理高宽比 (dy/dx)，旧数据缺失时默认为 1
  wl: WindowLevel;
  mask: Uint8Array | null;          // 可编辑的学生掩膜（与 image 尺寸一致）
  maskVersion: number;              // 掩膜在外部改变时递增以触发重绘
  showMask: boolean;
  editable: boolean;
  tool: Tool;
  brushSize: number;
  overlays?: Overlay[];
  orientation?: Orientation;
  maskFill?: RGBA;
  maskLine?: string;
  maskUnderOverlays?: boolean;
  onStrokeStart?: () => void;       // 笔画开始前（用于保存撤销快照）
  onStrokeEnd?: (changed: boolean) => void;
  onStrokeCancel?: () => void;      // 双指手势打断笔画时回滚
  onSliceStep?: (step:number) => void;
  canvasTestId?: string;
  scaleWithContainer?: boolean;
  preview?: boolean;
  onBlockedDraw?: () => void;       // 不可编辑时尝试绘制
  className?: string;
  box?: number[] | null;
  focusBox?: number[] | null;
  onBoxCancel?: () => void;
  onBoxChange?: (box: number[]) => void;
  onBoxComplete?: (box: number[]) => void;
  onPoint?: (x:number,y:number) => void;
  label?: string;
}

interface View { scale: number; ox: number; oy: number }

function fitView(w:number,h:number,{width,height}:ReturnType<typeof sliceDisplay>): View {
  const scale=Math.min(w/width,h/height)*0.94;
  return {scale,ox:(w-width*scale)/2,oy:(h-height*scale)/2};
}

function screenMatrix({scale,ox,oy}:View,layout:ReturnType<typeof sliceDisplay>) {
  return new DOMMatrix().translateSelf(ox,oy).scaleSelf(scale).multiplySelf(layout.matrix);
}

export const SliceViewer = forwardRef<SliceViewerHandle, Props>(function SliceViewer(props, ref) {
  const { image, wl, mask, maskVersion, showMask, editable, tool, overlays } = props;
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const view = useRef<View>({ scale: 1, ox: 0, oy: 0 });
  const fitted = useRef(false);
  const imgCanvas = useRef<HTMLCanvasElement | null>(null);
  const cssSize = useRef({ w: 0, h: 0 });
  const raf = useRef(0);
  const contour=useRef<{x:number;y:number}[]>([]);
  const linked=useContext(LinkedSliceContext);
  const plane=linked?.plane;
  const orientation=props.orientation;
  const layout=useMemo(()=>sliceDisplay(image?.width ?? 0,image?.height ?? 0,props.pixelAspect),
    [image?.width,image?.height,props.pixelAspect]);
  const layoutRef=useRef(layout);
  layoutRef.current=layout;
  const linkedRef=useRef(linked);
  linkedRef.current=linked;
  const propsRef = useRef(props);
  propsRef.current = props;

  // ---------------------------------------------------------------- 绘制
  const paint = useCallback(() => {
    const cv = canvasRef.current;
    const p = propsRef.current;
    if (!cv) return;
    const ctx = cv.getContext("2d")!;
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, cv.width, cv.height);
    if (!p.image || !imgCanvas.current) return;
    const w = p.image.width, h = p.image.height;
    const aspect=p.pixelAspect ?? 1;
    const geometry=layoutRef.current;
    let { scale, ox, oy } = view.current;
    const bounds = cssSize.current;
    // A retained pan can place an entire image outside the viewer.
    if (bounds.w && bounds.h && (ox >= bounds.w || oy >= bounds.h || ox + geometry.width * scale <= 0 || oy + geometry.height * scale <= 0)) {
      view.current = fitView(bounds.w,bounds.h,geometry);
      ({scale,ox,oy}=view.current);
      fitted.current = true;
    }
    const scaleY=scale*aspect;
    const matrix=screenMatrix(view.current,geometry);
    const {a,b,c,d,e,f}=matrix;
    cv.dataset.view=JSON.stringify({scale,ox,oy,scaleY,w,h,matrix:[a,b,c,d,e,f]});
    ctx.setTransform(dpr*a,dpr*b,dpr*c,dpr*d,dpr*e,dpr*f);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(imgCanvas.current, 0, 0);
    const lw = 1.6 / Math.max(scale,scaleY);
    const drawMask = () => {
      if (p.mask && p.showMask && p.mask.length === w * h) {
        ctx.drawImage(labelCanvas(p.mask, w, h, { 1: p.maskFill ?? COLORS.student }), 0, 0);
        strokeContour(ctx, p.mask, w, h, p.maskLine ?? COLORS.studentLine, lw);
      }
    };
    if (p.maskUnderOverlays) drawMask();
    for (const o of p.overlays ?? []) {
      ctx.drawImage(labelCanvas(o.labels, w, h, o.palette), 0, 0);
      for (const c of o.contour ?? []) {
        const bin = new Uint8Array(o.labels.length);
        for (let i = 0; i < bin.length; i++) bin[i] = (c.value < 0 ? o.labels[i] > 0 : o.labels[i] === c.value) ? 1 : 0;
        strokeContour(ctx, bin, w, h, c.color, lw);
      }
    }
    if (!p.maskUnderOverlays) drawMask();
    // 边框位置沿用相同变换，线宽和虚线长度以屏幕像素表示。
    ctx.scale(1/scale,1/scaleY);
    if(contour.current.length){
      ctx.beginPath();
      for(const [index,point] of contour.current.entries()){
        if(index===0)ctx.moveTo(point.x*scale,point.y*scaleY);
        else ctx.lineTo(point.x*scale,point.y*scaleY);
      }
      ctx.closePath();ctx.fillStyle="rgba(99,226,179,.22)";ctx.fill("evenodd");
      ctx.strokeStyle="#88f8d0";ctx.lineWidth=2;ctx.stroke();
    }
    if (p.box) {
      const [x0,y0,x1,y1] = p.box;
      ctx.strokeStyle = "#8be0db"; ctx.lineWidth = 2; ctx.setLineDash([5,3]);
      ctx.strokeRect(x0*scale,y0*scaleY,(x1-x0)*scale,(y1-y0)*scaleY); ctx.setLineDash([]);
    }
    if (p.focusBox) {
      const [x0,y0,x1,y1] = p.focusBox;
      ctx.strokeStyle = "#ffde65"; ctx.lineWidth = 2;
      ctx.strokeRect(x0*scale,y0*scaleY,(x1-x0)*scale,(y1-y0)*scaleY);
    }
    if (!p.preview) {
      ctx.strokeStyle = "rgba(255,255,255,0.25)";
      ctx.lineWidth = 1;
      ctx.strokeRect(0,0,w*scale,h*scaleY);
    }

  }, []);

  const draw = useCallback(() => {
    cancelAnimationFrame(raf.current);
    raf.current=requestAnimationFrame(paint);
  },[paint]);
  useEffect(()=>()=>cancelAnimationFrame(raf.current),[]);

  const fit = useCallback(() => {
    const p = propsRef.current;
    const { w, h } = cssSize.current;
    if (!p.image || !w || !h) return;
    view.current = fitView(w,h,layoutRef.current);
    fitted.current = true;
    draw();
  }, [draw]);

  const clampZoom = useCallback((requested:number) => {
    const p=propsRef.current;
    const {w,h}=cssSize.current;
    if (!p.image || !w || !h) return requested;
    const fittedScale=fitView(w,h,layoutRef.current).scale;
    // On a narrow screen a correctly fitted thick-slice volume may already be below 0.5.
    return Math.max(Math.min(0.5,fittedScale/4),Math.min(Math.max(120,fittedScale*8),requested));
  }, []);

  const zoomAt = useCallback((f: number, cx: number, cy: number) => {
    const v = view.current;
    const ns = clampZoom(v.scale * f);
    const k = ns / v.scale;
    view.current = { scale: ns, ox: cx - (cx - v.ox) * k, oy: cy - (cy - v.oy) * k };
    draw();
  }, [draw,clampZoom]);

  useImperativeHandle(ref, () => ({
    fit,
    actualSize: () => {
      const scale=1/Math.min(1, propsRef.current.pixelAspect ?? 1);
      zoomAt(scale/view.current.scale, cssSize.current.w/2, cssSize.current.h/2);
    },
    zoomBy: (f: number) => zoomAt(f, cssSize.current.w / 2, cssSize.current.h / 2),
  }), [fit, zoomAt]);

  // 影像或窗宽窗位改变 -> 重新生成灰度画布
  useLayoutEffect(() => {
    imgCanvas.current = image ? grayCanvas(image, wl) : null;
  }, [image, wl.window, wl.level]);

  // 新影像尺寸不同（切换病例）时重新适配
  const lastDims = useRef("");
  useLayoutEffect(() => {
    if (!image) return; // 加载中不重置视图，切换切片时保留缩放/平移
    const d = `${image.case_id}:${plane}:${image.width}x${image.height}:${props.pixelAspect ?? 1}`;
    if (d !== lastDims.current) {
      lastDims.current = d;
      fitted.current = false;
      fit();
    }
  }, [image, plane, props.pixelAspect, fit]);

  useLayoutEffect(() => { paint(); }, [image, layout, wl.window, wl.level, mask, maskVersion, showMask, props.maskFill, props.maskLine, overlays, props.box, props.focusBox, paint]);

  // 尺寸变化：更新画布像素尺寸，并保持视图中心对应的图像位置不变
  useLayoutEffect(() => {
    const wrap = wrapRef.current, cv = canvasRef.current;
    if (!wrap || !cv) return;
    const resize = () => {
      const r = wrap.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const dpr = window.devicePixelRatio || 1;
      const old = cssSize.current;
      if(old.w===r.width && old.h===r.height && cv.width===Math.round(r.width*dpr) && cv.height===Math.round(r.height*dpr)) return;
      cssSize.current = { w: r.width, h: r.height };
      cv.width = Math.max(1, Math.round(r.width * dpr));
      cv.height = Math.max(1, Math.round(r.height * dpr));
      cv.style.width = `${r.width}px`;
      cv.style.height = `${r.height}px`;
      if (!fitted.current) fit();
      else if (old.w && old.h) {
        const v = view.current;
        const p = propsRef.current;
        // Preserve the same image centre and zoom relative to fit in both grid and expanded views.
        let ratio = 1;
        if (p.scaleWithContainer && p.image) {
          const fitScale = (w:number,h:number) => fitView(w,h,layoutRef.current).scale;
          ratio = fitScale(r.width,r.height) / fitScale(old.w,old.h);
        }
        view.current = { scale:v.scale * ratio,
          ox:r.width/2 + (v.ox - old.w/2)*ratio, oy:r.height/2 + (v.oy - old.h/2)*ratio };
      }
      paint();
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(wrap);
    return () => ro.disconnect();
  }, [fit, paint]);

  // ---------------------------------------------------------------- 指针交互
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{
    mode: "none" | "draw" | "contour" | "pan" | "pinch" | "blocked" | "box" | "point";
    box?: number[];
    last?: { x: number; y: number };     // 屏幕坐标（pan）或图像坐标（draw）
    changed?: boolean;
    pinch?: { d0: number; mid0: { x: number; y: number }; v0: View };
  }>({ mode: "none" });
  const spaceDown = useRef(false);

  useEffect(() => {
    const kd = (e: KeyboardEvent) => { if (e.code === "Space" && (e.target as HTMLElement)?.tagName !== "INPUT") spaceDown.current = true; };
    const ku = (e: KeyboardEvent) => { if (e.code === "Space") spaceDown.current = false; };
    window.addEventListener("keydown", kd);
    window.addEventListener("keyup", ku);
    return () => { window.removeEventListener("keydown", kd); window.removeEventListener("keyup", ku); };
  }, []);

  const local = (e: { clientX: number; clientY: number }) => {
    const r = canvasRef.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  const toImage = (pt: { x: number; y: number }) => {
    return screenMatrix(view.current,layoutRef.current).inverse().transformPoint(pt);
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const p = propsRef.current;
    if (!p.image) return;
    e.preventDefault();
    canvasRef.current!.setPointerCapture(e.pointerId);
    const pt = local(e);
    pointers.current.set(e.pointerId, pt);
    const g = gesture.current;
    if (pointers.current.size === 2) {
      if (g.mode === "draw") p.onStrokeCancel?.();
      if (g.mode === "contour") {contour.current=[];p.onStrokeCancel?.();draw();}
      if (g.mode === "box") p.onBoxCancel?.();
      const [a, b] = [...pointers.current.values()];
      g.mode = "pinch";
      g.pinch = { d0: Math.hypot(a.x - b.x, a.y - b.y) || 1, mid0: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, v0: { ...view.current } };
      return;
    }
    if (pointers.current.size > 2) return;
    const wantsPan = p.tool === "pan" || e.button === 1 || e.button === 2 || spaceDown.current;
    if (wantsPan) {
      g.mode = "pan";
      g.last = pt;
      return;
    }
    if (!p.editable || !p.mask) {
      g.mode = "blocked";
      p.onBlockedDraw?.();
      return;
    }
    if (p.tool === "point") {
      g.mode = "point";
      return;
    }
    if (p.tool === "box") {
      g.mode = "box"; g.last = toImage(pt); g.box = undefined;
      return;
    }
    if(p.tool==="contour"){
      g.mode="contour"; contour.current=[toImage(pt)]; p.onStrokeStart?.();draw();return;
    }
    g.mode = "draw";
    p.onStrokeStart?.();
    const ip = toImage(pt);
    g.last = ip;
    g.changed = paintDisk(p.mask, p.image.width, p.image.height, ip.x, ip.y, p.brushSize, p.tool === "eraser" ? 0 : 1);
    draw();
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!pointers.current.has(e.pointerId)) return;
    const p = propsRef.current;
    const pt = local(e);
    pointers.current.set(e.pointerId, pt);
    const g = gesture.current;
    if (g.mode === "pinch" && g.pinch && pointers.current.size >= 2) {
      const [a, b] = [...pointers.current.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const { v0, d0, mid0 } = g.pinch;
      const s = clampZoom(v0.scale * (d / d0));
      const zoom=s/v0.scale;
      view.current = { scale:s, ox:mid.x-(mid0.x-v0.ox)*zoom, oy:mid.y-(mid0.y-v0.oy)*zoom };
      draw();
    } else if (g.mode === "pan" && g.last) {
      view.current = { ...view.current, ox: view.current.ox + pt.x - g.last.x, oy: view.current.oy + pt.y - g.last.y };
      g.last = pt;
      draw();
    } else if (g.mode === "box" && g.last && p.image) {
      const ip = toImage(pt);
      const clamp = (v: number, max: number) => Math.max(0,Math.min(max,v));
      g.box = [clamp(Math.min(g.last.x,ip.x),p.image.width),clamp(Math.min(g.last.y,ip.y),p.image.height),
        clamp(Math.max(g.last.x,ip.x),p.image.width),clamp(Math.max(g.last.y,ip.y),p.image.height)];
      p.onBoxChange?.(g.box);
    } else if (g.mode === "contour") {
      contour.current.push(toImage(pt));draw();
    } else if (g.mode === "draw" && g.last && p.mask && p.image) {
      const ip = toImage(pt);
      const ch = paintLine(p.mask, p.image.width, p.image.height, g.last.x, g.last.y, ip.x, ip.y, p.brushSize, p.tool === "eraser" ? 0 : 1);
      g.changed = g.changed || ch;
      g.last = ip;
      if (ch) draw();
    }
  };

  const endPointer = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!pointers.current.has(e.pointerId)) return;
    pointers.current.delete(e.pointerId);
    const g = gesture.current;
    if(g.mode==="contour"){
      const points=contour.current,p=propsRef.current;
      contour.current=[];g.mode="none";
      if(e.type!=="pointercancel" && p.image && p.mask){
        points.push(toImage(local(e)));
        p.onStrokeEnd?.(fillContour(p.mask,p.image.width,p.image.height,points));
      } else p.onStrokeCancel?.();
      draw();return;
    }
    if (g.mode === "point") {
      g.mode = "none";
      const ip = toImage(local(e)), p = propsRef.current;
      if(e.type !== "pointercancel" && p.editable && p.image && ip.x>=0 && ip.x<p.image.width && ip.y>=0 && ip.y<p.image.height)
        p.onPoint?.(Math.floor(ip.x), Math.floor(ip.y));
      return;
    }
    if (g.mode === "box") {
      if (e.type !== "pointercancel" && g.box && g.box[2]-g.box[0] >= 2 && g.box[3]-g.box[1] >= 2) propsRef.current.onBoxComplete?.(g.box);
      else propsRef.current.onBoxCancel?.();
      g.mode = "none";
      return;
    }
    if (g.mode === "draw") {
      if (e.type === "pointercancel" && propsRef.current.onStrokeCancel) propsRef.current.onStrokeCancel();
      else propsRef.current.onStrokeEnd?.(!!g.changed);
      g.mode = "none";
    } else if (pointers.current.size === 0) {
      g.mode = "none";
    } else if (g.mode === "pinch" && pointers.current.size < 2) {
      g.mode = "blocked"; // 剩余手指抬起前不开始新笔画
    }
  };

  const onWheel = useCallback((e: WheelEvent) => {
    e.preventDefault();
    if (pointers.current.size) return;
    const step=linkedRef.current?.advance ?? propsRef.current.onSliceStep;
    if (step && !e.ctrlKey && !e.metaKey) {
      if (e.deltaY) step(Math.sign(e.deltaY));
      return;
    }
    const r = canvasRef.current!.getBoundingClientRect();
    zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }, [zoomAt]);

  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv) return;
    cv.addEventListener("wheel", onWheel, { passive: false });
    return () => cv.removeEventListener("wheel", onWheel);
  }, [onWheel]);

  const cursor = tool === "pan" ? "grab" : editable ? "crosshair" : "not-allowed";

  return (
    <div className={`viewer ${props.className ?? ""}`}>
      {props.label && <div className="viewer-tag">{props.label}</div>}
      <div className="viewer-canvas-wrap" ref={wrapRef}>
        <canvas
          onDoubleClick={props.preview ? fit : undefined}
          ref={canvasRef}
          data-testid={props.canvasTestId ?? "slice-canvas"}
          style={{ cursor, touchAction: "none" }}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endPointer}
          onPointerCancel={endPointer}
          onContextMenu={(e) => e.preventDefault()}
        />
        {orientation && (
          <>
            <span className="ori ori-top" title={orientation.top.zh}>{orientation.top.letter}</span>
            <span className="ori ori-bottom" title={orientation.bottom.zh}>{orientation.bottom.letter}</span>
            <span className="ori ori-left" title={orientation.left.zh}>{orientation.left.letter}</span>
            <span className="ori ori-right" title={orientation.right.zh}>{orientation.right.letter}</span>
          </>
        )}
      </div>
    </div>
  );
});


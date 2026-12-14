// 静态切片渲染（参考病例、结果对照、管理预览）。按整数倍放大，轮廓沿像素边界绘制。
import { useEffect, useRef } from "react";
import type { Orientation, SlicePayload } from "../lib/api";
import { displayOrientation, prepareSliceCanvas, sliceDisplay } from "../lib/sliceDisplay";
import { defaultWL, grayCanvas, labelCanvas, strokeContour, type RGBA, type WindowLevel } from "../lib/render";

export interface Layer {
  labels: Uint8Array;
  fill?: Record<number, RGBA>;
  contours?: { value: number; color: string }[]; // value = -1 表示任意非零
}

interface Props {
  image: SlicePayload;
  layers?: Layer[];
  wl?: WindowLevel;
  orientation?: Orientation;
  caption?: string;
  testId?: string;
}

export function StaticSlice({ image, layers = [], wl, orientation:edges, caption, testId }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);
  const orientation=displayOrientation(image.plane,edges);
  useEffect(() => {
    const cv = ref.current;
    if (!cv) return;
    const w = image.width, h = image.height;
    const layout=sliceDisplay(image.plane,w,h);
    const k = Math.max(4, Math.ceil(480 / layout.width));
    const ctx=prepareSliceCanvas(cv,layout,k);
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(grayCanvas(image, wl ?? defaultWL(image)), 0, 0);
    for (const l of layers) {
      if (l.fill) ctx.drawImage(labelCanvas(l.labels, w, h, l.fill), 0, 0);
      for (const c of l.contours ?? []) {
        const bin = new Uint8Array(l.labels.length);
        for (let i = 0; i < bin.length; i++) bin[i] = (c.value < 0 ? l.labels[i] > 0 : l.labels[i] === c.value) ? 1 : 0;
        strokeContour(ctx, bin, w, h, c.color, 2 / k);
      }
    }
  }, [image, layers, wl]);
  return (
    <figure className="static-slice" data-testid={testId}>
      <div className="static-wrap">
        <canvas ref={ref} />
        {orientation && (
          <>
            <span className="ori ori-top">{orientation.top.letter}</span>
            <span className="ori ori-bottom">{orientation.bottom.letter}</span>
            <span className="ori ori-left">{orientation.left.letter}</span>
            <span className="ori ori-right">{orientation.right.letter}</span>
          </>
        )}
      </div>
      {caption && <figcaption>{caption}</figcaption>}
    </figure>
  );
}

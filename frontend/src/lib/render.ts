// 影像渲染：窗宽窗位映射、掩膜着色、像素边界轮廓
import type { SlicePayload } from "./api";

export type RGBA = [number, number, number, number];

export interface WindowLevel { window: number; level: number }

export function defaultWL(s: Pick<SlicePayload, "p_low" | "p_high">): WindowLevel {
  const w = Math.max(1e-3, s.p_high - s.p_low);
  return { window: w, level: s.p_low + w / 2 };
}

/** 生成原始分辨率（w×h）的灰度画布。 */
export type GrayImage = Pick<SlicePayload, "width" | "height"> & {data: ArrayLike<number>};

export function grayCanvas(s: GrayImage, wl: WindowLevel): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = s.width;
  c.height = s.height;
  const ctx = c.getContext("2d")!;
  const img = ctx.createImageData(s.width, s.height);
  const lo = wl.level - wl.window / 2;
  const scale = 255 / Math.max(1e-6, wl.window);
  for (let i = 0; i < s.data.length; i++) {
    const v = Math.max(0, Math.min(255, (s.data[i] - lo) * scale));
    img.data[4 * i] = v;
    img.data[4 * i + 1] = v;
    img.data[4 * i + 2] = v;
    img.data[4 * i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  return c;
}

/** 将类别图（每像素一个类别值）按调色板着色为原始分辨率画布。 */
export function labelCanvas(labels: Uint8Array, w: number, h: number, palette: Record<number, RGBA>): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const ctx = c.getContext("2d")!;
  const img = ctx.createImageData(w, h);
  for (let i = 0; i < labels.length; i++) {
    const p = palette[labels[i]];
    if (!p) continue;
    img.data[4 * i] = p[0];
    img.data[4 * i + 1] = p[1];
    img.data[4 * i + 2] = p[2];
    img.data[4 * i + 3] = p[3];
  }
  ctx.putImageData(img, 0, 0);
  return c;
}

/** 在当前变换下沿像素边界绘制二值掩膜的外轮廓（坐标单位 = 图像像素）。 */
export function strokeContour(ctx: CanvasRenderingContext2D, mask: Uint8Array, w: number, h: number, color: string, lineWidth: number) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth;
  ctx.beginPath();
  const at = (x: number, y: number) => (x >= 0 && y >= 0 && x < w && y < h ? mask[y * w + x] : 0);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      if (!mask[y * w + x]) continue;
      if (!at(x, y - 1)) { ctx.moveTo(x, y); ctx.lineTo(x + 1, y); }
      if (!at(x, y + 1)) { ctx.moveTo(x, y + 1); ctx.lineTo(x + 1, y + 1); }
      if (!at(x - 1, y)) { ctx.moveTo(x, y); ctx.lineTo(x, y + 1); }
      if (!at(x + 1, y)) { ctx.moveTo(x + 1, y); ctx.lineTo(x + 1, y + 1); }
    }
  }
  ctx.stroke();
  ctx.restore();
}

// 统一配色（色觉友好：蓝绿 / 橙 / 品红）
export const COLORS = {
  student: [56, 132, 255, 110] as RGBA,
  studentLine: "#3d8bff",
  gt: [255, 196, 0, 110] as RGBA,
  gtLine: "#ffc400",
  tp: [24, 170, 140, 160] as RGBA,
  fn: [255, 140, 0, 190] as RGBA,
  fp: [220, 40, 160, 180] as RGBA,
  anterior: [255, 140, 0, 130] as RGBA,
  posterior: [0, 160, 255, 130] as RGBA,
  refLine: "#ffd54a",
};

export function rgba(c: RGBA): string {
  return `rgba(${c[0]},${c[1]},${c[2]},${(c[3] / 255).toFixed(2)})`;
}

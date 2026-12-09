// 首页卡片插图：用学习参考库的真实切片与数据集标注离屏渲染（只使用参考库病例，不涉及题目答案）。
import { api, type SlicePayload } from "./api";
import { b64ToBytes } from "./mask";
import { defaultWL, grayCanvas, labelCanvas, strokeContour, type RGBA } from "./render";

export type ArtStyle = "plain" | "tint" | "parts";

export interface ArtOptions {
  style: ArtStyle;
  accent?: [number, number, number];
  width?: number;
  height?: number;
  zoom?: number;
}

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  const n = parseInt(h.length === 3 ? h.split("").map((c) => c + c).join("") : h, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** 先最近邻放大到中间尺寸再平滑缩放：保留体素结构，同时避免大倍数插值的模糊。 */
function upscale(src: HTMLCanvasElement, k: number): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = src.width * k;
  c.height = src.height * k;
  const ctx = c.getContext("2d")!;
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(src, 0, 0, c.width, c.height);
  return c;
}

/** 双色调：暗部 → 强调色 → 亮部，仅改变显示颜色，不改变影像结构。 */
function duotone(gray: HTMLCanvasElement, accent: [number, number, number]): HTMLCanvasElement {
  const ctx = gray.getContext("2d")!;
  const img = ctx.getImageData(0, 0, gray.width, gray.height);
  const d = img.data;
  const lo: [number, number, number] = [6, 6, 12];
  for (let i = 0; i < d.length; i += 4) {
    const t = d[i] / 255;
    for (let ch = 0; ch < 3; ch++) {
      d[i + ch] = t < 0.6
        ? lo[ch] + (accent[ch] - lo[ch]) * (t / 0.6)
        : accent[ch] + (245 - accent[ch]) * ((t - 0.6) / 0.4);
    }
  }
  ctx.putImageData(img, 0, 0);
  return gray;
}

export function renderArt(s: SlicePayload, o: ArtOptions): string {
  const W = o.width ?? 720;
  const H = o.height ?? 480;
  const c = document.createElement("canvas");
  c.width = W;
  c.height = H;
  const ctx = c.getContext("2d")!;
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, W, H);
  const scale = Math.max(W / s.width, H / s.height) * (o.zoom ?? 1.04);
  const ox = (W - s.width * scale) / 2;
  const oy = (H - s.height * scale) / 2;
  const K = 3;
  const accent = o.accent ?? [129, 140, 248];
  const wl = defaultWL(s);
  let base = grayCanvas(s, { window: wl.window * 0.9, level: wl.level });
  if (o.style !== "parts") base = duotone(base, accent);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(upscale(base, K), ox, oy, s.width * scale, s.height * scale);

  if (o.style !== "plain" && s.labels) {
    const lab = b64ToBytes(s.labels);
    const palette: Record<number, RGBA> = o.style === "parts"
      ? { 1: [255, 140, 0, 125], 2: [0, 160, 255, 125] }
      : { 1: [255, 255, 255, 70], 2: [255, 255, 255, 70] };
    ctx.drawImage(upscale(labelCanvas(lab, s.width, s.height, palette), K), ox, oy, s.width * scale, s.height * scale);
    ctx.save();
    ctx.translate(ox, oy);
    ctx.scale(scale, scale);
    if (o.style === "parts") {
      strokeContour(ctx, lab.map((v) => (v === 1 ? 1 : 0)), s.width, s.height, "#ffb347", 2 / scale);
      strokeContour(ctx, lab.map((v) => (v === 2 ? 1 : 0)), s.width, s.height, "#5cc8ff", 2 / scale);
    } else {
      strokeContour(ctx, lab.map((v) => (v > 0 ? 1 : 0)), s.width, s.height, "rgba(255,255,255,0.95)", 2 / scale);
    }
    ctx.restore();
  }

  // 暗角，让卡片信息更易读
  const vg = ctx.createRadialGradient(W / 2, H * 0.45, Math.min(W, H) * 0.25, W / 2, H / 2, Math.max(W, H) * 0.75);
  vg.addColorStop(0, "rgba(0,0,0,0)");
  vg.addColorStop(1, "rgba(0,0,0,0.5)");
  ctx.fillStyle = vg;
  ctx.fillRect(0, 0, W, H);
  return c.toDataURL("image/jpeg", 0.9);
}

interface RefCaseBrief { case_id: string; thumb_slice: number; n_qualifying: number }

export interface ArtSpec { style: ArtStyle; accent?: string; zoom?: number }

/** 从参考库挑选若干病例（按含海马切片数排序后等间隔抽取，结果确定），渲染为插图。 */
export async function loadReferenceArt(specs: ArtSpec[], size: { width: number; height: number } = { width: 720, height: 480 }, dataset?: string) {
  const cases = await api.get<RefCaseBrief[]>(`/api/reference/cases${dataset ? `?dataset=${encodeURIComponent(dataset)}` : ""}`);
  if (cases.length === 0) return [];
  const sorted = [...cases].sort((a, b) => b.n_qualifying - a.n_qualifying || a.case_id.localeCompare(b.case_id));
  const step = Math.max(1, Math.floor(sorted.length / (specs.length + 1)));
  const picks = specs.map((_, i) => sorted[(i * step) % sorted.length]);
  const slices = await Promise.all(picks.map((c) => api.get<SlicePayload>(`/api/reference/cases/${c.case_id}/slices/${c.thumb_slice}`)));
  return slices.map((s, i) => ({
    case_id: picks[i].case_id,
    slice_index: picks[i].thumb_slice,
    url: renderArt(s, { style: specs[i].style, accent: specs[i].accent ? hexToRgb(specs[i].accent!) : undefined, zoom: specs[i].zoom, ...size }),
  }));
}

// ------------------------------------------------------------------ 部位图块（未接入数据集时使用的示意图）

type IconNode = [string, Record<string, string | number>][];

/** 把 Hugeicons 图标数据转成 SVG 字符串。 */
export function iconSvg(icon: unknown, color: string, size = 24): string {
  const nodes = icon as IconNode;
  const body = nodes.map(([tag, attrs]) => {
    const a = Object.entries(attrs)
      .filter(([k]) => k !== "key")
      .map(([k, v]) => `${k.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}="${String(v).replace(/currentColor/g, color)}"`)
      .join(" ");
    return `<${tag} ${a}/>`;
  }).join("");
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none">${body}</svg>`;
}

function loadImg(src: string): Promise<HTMLImageElement> {
  return new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = src; });
}

/** 生成部位示意图块：莫兰迪底色 + 图标 + 中英文名称（明确为示意图，不是影像）。 */
export async function organTile(o: { accent: string; icon: unknown; title: string; subtitle: string; status: string }): Promise<string> {
  const S = 480;
  const c = document.createElement("canvas");
  c.width = S; c.height = S;
  const ctx = c.getContext("2d")!;
  const [r, g, b] = hexToRgb(o.accent);
  const grd = ctx.createLinearGradient(0, 0, S, S);
  grd.addColorStop(0, `rgb(${Math.min(255, r + 40)},${Math.min(255, g + 40)},${Math.min(255, b + 40)})`);
  grd.addColorStop(1, `rgb(${Math.max(0, r - 30)},${Math.max(0, g - 30)},${Math.max(0, b - 30)})`);
  ctx.fillStyle = grd;
  ctx.fillRect(0, 0, S, S);
  // 柔和圆形纹理
  ctx.globalAlpha = 0.18;
  ctx.fillStyle = "#fff";
  ctx.beginPath(); ctx.arc(S * 0.78, S * 0.22, S * 0.32, 0, Math.PI * 2); ctx.fill();
  ctx.beginPath(); ctx.arc(S * 0.12, S * 0.9, S * 0.25, 0, Math.PI * 2); ctx.fill();
  ctx.globalAlpha = 1;
  const svg = iconSvg(o.icon, "#ffffff", 200);
  try {
    const img = await loadImg(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
    ctx.drawImage(img, S / 2 - 110, S * 0.16, 220, 220);
  } catch { /* 图标加载失败时只保留文字 */ }
  ctx.fillStyle = "#ffffff";
  ctx.textAlign = "center";
  ctx.font = "700 52px 'Inter Variable', 'PingFang SC', 'Microsoft YaHei', sans-serif";
  ctx.fillText(o.title, S / 2, S * 0.75, S - 32);
  ctx.globalAlpha = 0.85;
  ctx.font = "500 26px 'Inter Variable', sans-serif";
  ctx.fillText(o.subtitle.toUpperCase(), S / 2, S * 0.83, S - 32);
  ctx.globalAlpha = 1;
  ctx.font = "600 22px 'Inter Variable', 'PingFang SC', sans-serif";
  const w = ctx.measureText(o.status).width + 32;
  ctx.fillStyle = "rgba(255,255,255,0.22)";
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(S / 2 - w / 2, S * 0.88, w, 36, 18); else ctx.rect(S / 2 - w / 2, S * 0.88, w, 36);
  ctx.fill();
  ctx.fillStyle = "#ffffff";
  ctx.fillText(o.status, S / 2, S * 0.88 + 26);
  return c.toDataURL("image/png");
}

/** 已接入数据集的图块：该数据集参考库真实切片 + 标注轮廓 + 名称条。 */
export async function datasetTile(ds: { id: string; accent: string; organ: string; organ_en: string }): Promise<string | null> {
  const art = await loadReferenceArt([{ style: "tint", accent: ds.accent, zoom: 1.15 }], { width: 480, height: 480 }, ds.id).catch(() => []);
  if (!art.length) return null;
  return sliceTile(art[0].url, ds.organ, ds.organ_en + " · 已接入");
}

/** 保留切片宽高比，并在下沿叠加数据集名称。 */
export async function sliceTile(src: string, title: string, subtitle: string): Promise<string> {
  const img = await loadImg(src);
  const S = 480;
  const c = document.createElement("canvas");
  c.width = S; c.height = S;
  const ctx = c.getContext("2d")!;
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, S, S);
  const scale = S / Math.max(img.naturalWidth, img.naturalHeight);
  const w = img.naturalWidth * scale, h = img.naturalHeight * scale;
  ctx.drawImage(img, (S - w) / 2, (S - h) / 2, w, h);
  const grd = ctx.createLinearGradient(0, S * 0.55, 0, S);
  grd.addColorStop(0, "rgba(0,0,0,0)");
  grd.addColorStop(1, "rgba(20,18,24,0.85)");
  ctx.fillStyle = grd;
  ctx.fillRect(0, 0, S, S);
  ctx.fillStyle = "#fff";
  ctx.textAlign = "center";
  ctx.font = "700 52px 'Inter Variable', 'PingFang SC', 'Microsoft YaHei', sans-serif";
  ctx.fillText(title, S / 2, S * 0.83, S - 32);
  ctx.globalAlpha = 0.85;
  ctx.font = "500 26px 'Inter Variable', sans-serif";
  ctx.fillText(subtitle.toUpperCase(), S / 2, S * 0.91, S - 32);
  return c.toDataURL("image/jpeg", 0.9);
}

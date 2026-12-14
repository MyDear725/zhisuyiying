import type { Overlay } from "../components/SliceViewer";
import { b64ToBytes } from "./mask";
import type { RGBA } from "./render";

export function currentLabelStyle(transparency:number) {
  const opacity=(100-transparency)/100;
  // Keep the edge readable over the fill, fading both completely at 100%.
  const fill:RGBA=[0,153,255,Math.round(255*opacity)];
  return {fill,line:"rgba(66,190,255,"+Math.sqrt(opacity)+")"};
}

const swatches = [
  [74, 208, 185], [246, 154, 105], [119, 167, 248], [228, 126, 172],
  [173, 210, 114], [184, 145, 239], [250, 205, 112], [95, 194, 226],
  [234, 132, 115], [135, 206, 156], [210, 159, 215], [151, 179, 232],
];

export function labelColor(value: number): RGBA {
  const swatch = swatches[value - 1];
  if (swatch) return [swatch[0], swatch[1], swatch[2], 130];
  const hue = (value * 137.507764) % 360;
  const channel = (offset:number) => {
    const k = (offset + hue / 30) % 12;
    return Math.round(255 * (.66 - .25 * Math.max(-1, Math.min(k - 3, 9 - k, 1))));
  };
  return [channel(0), channel(8), channel(4), 130];
}

export function labelOverlay(labels: Uint8Array): Overlay {
  const palette: Record<number, RGBA> = {};
  for (const value of new Set(labels)) if (value > 0) palette[value] = labelColor(value);
  return {labels, palette};
}

export function unpackLabelLayers(layers: Record<string,string> | undefined, size:number) {
  const result: Record<number,Overlay> = {};
  for (const [key, encoded] of Object.entries(layers ?? {})) {
    const bytes = b64ToBytes(encoded);
    if (bytes.length !== Math.ceil(size / 8)) throw new Error("标签叠加与切片尺寸不一致。");
    const labels = new Uint8Array(size);
    for (let i = 0; i < size; i++) labels[i] = (bytes[i >> 3] >> (i & 7)) & 1;
    result[Number(key)] = {labels, palette:{1:labelColor(Number(key))}};
  }
  return result;
}

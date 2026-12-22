import { b64ToBytes } from "./mask";
import { labelColor } from "./volumeLabels";

export type SurfaceSource = "image" | "reference" | "version";
export interface SurfaceResponse {
  source: SurfaceSource;
  level?: number | null;
  meshes: { label: number; vertices: string; faces: string }[];
}

interface Mesh {
  label: number;
  vertices: Float32Array;
  faces: Uint32Array;
  projected: Float32Array;
  color: number[];
}
export interface SurfaceModel {
  meshes: Mesh[];
  center: number[];
  radius: number;
  triangleCount: number;
}
export interface ViewAngle { yaw: number; pitch: number; zoom: number }
export const initialView: ViewAngle = { yaw: 0.42, pitch: 0.2, zoom: 1 };

export function readSurface(response: SurfaceResponse, source: SurfaceSource): SurfaceModel {
  const invalid = "模型几何数据无效，请重新生成。";
  if (response?.source !== source || !Array.isArray(response.meshes)) throw new Error(invalid);
  const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
  const meshes: Mesh[] = [];
  let triangleCount = 0;
  for (const item of response.meshes) {
    const xyz = b64ToBytes(item.vertices), triangles = b64ToBytes(item.faces);
    if (xyz.length % 12 || triangles.length % 12 || !Number.isInteger(item.label)) throw new Error(invalid);
    if (!triangles.length) continue;
    const points = new DataView(xyz.buffer, xyz.byteOffset, xyz.byteLength);
    const indices = new DataView(triangles.buffer, triangles.byteOffset, triangles.byteLength);
    const vertices = new Float32Array(xyz.length / 4), faces = new Uint32Array(triangles.length / 4);
    for (let i = 0; i < vertices.length; i++) {
      const mm = points.getFloat32(i * 4, true);
      if (!Number.isFinite(mm)) throw new Error(invalid);
      vertices[i] = mm;
      const axis = i % 3;
      low[axis] = Math.min(low[axis], mm);
      high[axis] = Math.max(high[axis], mm);
    }
    for (let i = 0; i < faces.length; i++) {
      const index = indices.getUint32(i * 4, true);
      if (index >= vertices.length / 3) throw new Error(invalid);
      faces[i] = index;
    }
    triangleCount += faces.length / 3;
    meshes.push({ label: item.label, vertices, faces, projected: new Float32Array(vertices.length),
      color: source === "image" ? [200, 211, 221] : labelColor(item.label).slice(0, 3) });
  }
  if (!meshes.length) return { meshes, center: [0, 0, 0], radius: 1, triangleCount: 0 };
  const center = low.map((v, i) => (v + high[i]) / 2);
  const radius = Math.hypot(...high.map((v, i) => v - center[i])) || 1;
  return { meshes, center, radius, triangleCount };
}

// Orthographic projection in RAS millimetres. A depth buffer also resolves occlusion
// between intersecting label meshes on browsers without hardware acceleration.
export function createSurfaceRenderer(canvas: HTMLCanvasElement, background: [number, number, number] = [30, 34, 42]) {
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx) throw new Error("浏览器无法创建模型画布。仍可在下方浏览三视图。");
  let frame: ImageData, depth: Float32Array;
  return (model: SurfaceModel, view: ViewAngle, selected: number | null) => {
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const density = Math.min(window.devicePixelRatio || 1, 1.5, 1280 / box.width, 800 / box.height);
    const width = Math.max(1, Math.round(box.width * density));
    const height = Math.max(1, Math.round(box.height * density));
    if (!frame || frame.width !== width || frame.height !== height) {
      canvas.width = width;
      canvas.height = height;
      frame = ctx.createImageData(width, height);
      depth = new Float32Array(width * height);
    }
    const pixels = frame.data;
    for (let i = 0; i < pixels.length; i += 4) {
      pixels[i] = background[0]; pixels[i + 1] = background[1]; pixels[i + 2] = background[2]; pixels[i + 3] = 255;
    }
    depth.fill(-Infinity);
    const cy = Math.cos(view.yaw), sy = Math.sin(view.yaw);
    const cp = Math.cos(view.pitch), sp = Math.sin(view.pitch);
    const scale = 0.46 * Math.min(width, height) * view.zoom / model.radius;
    const [mx, my, mz] = model.center;
    for (const mesh of model.meshes) {
      if (selected !== null && mesh.label !== selected) continue;
      const { vertices, projected, color, faces } = mesh;
      for (let i = 0; i < vertices.length; i += 3) {
        const x = vertices[i] - mx, y = vertices[i + 1] - my, z = vertices[i + 2] - mz;
        const anterior = sy * x + cy * y;
        projected[i] = width / 2 + scale * (-cy * x + sy * y);
        projected[i + 1] = height / 2 - scale * (cp * z - sp * anterior);
        projected[i + 2] = scale * (cp * anterior + sp * z);
      }
      for (let i = 0; i < faces.length; i += 3) {
        const a = faces[i] * 3, b = faces[i + 1] * 3, c = faces[i + 2] * 3;
        const ax = projected[a], ay = projected[a + 1], az = projected[a + 2];
        const bx = projected[b], by = projected[b + 1], cx = projected[c], dy = projected[c + 1];
        const ux = bx - ax, uy = by - ay, uz = projected[b + 2] - az;
        const vx = cx - ax, vy = dy - ay, vz = projected[c + 2] - az;
        const nz = ux * vy - uy * vx;
        if (Math.abs(nz) < 1e-7) continue;
        const left = Math.max(0, Math.ceil(Math.min(ax, bx, cx) - 0.5));
        const right = Math.min(width - 1, Math.floor(Math.max(ax, bx, cx) - 0.5));
        const top = Math.max(0, Math.ceil(Math.min(ay, by, dy) - 0.5));
        const bottom = Math.min(height - 1, Math.floor(Math.max(ay, by, dy) - 0.5));
        if (left > right || top > bottom) continue;
        const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz;
        const light = Math.sign(nz) * (-0.32 * nx - 0.40 * ny + 0.85 * nz) / Math.sqrt(nx*nx + ny*ny + nz*nz);
        const intensity = 0.4 + 0.6 * Math.max(0, light);
        const r = Math.round(color[0] * intensity), g = Math.round(color[1] * intensity), blue = Math.round(color[2] * intensity);
        // Barycentric coordinates advance linearly along each row.
        const db = vy / nz, dc = -uy / nz;
        for (let y = top; y <= bottom; y++) {
          const y0 = y + 0.5 - ay, x0 = left + 0.5 - ax;
          let wb = (x0 * vy - y0 * vx) / nz, wc = (ux * y0 - uy * x0) / nz;
          for (let x = left, p = y * width + left; x <= right; x++, p++, wb += db, wc += dc) {
            if (wb < 0 || wc < 0 || wb + wc > 1) continue;
            const z = az + wb * uz + wc * vz;
            if (z <= depth[p]) continue;
            depth[p] = z;
            const offset = p * 4;
            pixels[offset] = r; pixels[offset + 1] = g; pixels[offset + 2] = blue;
          }
        }
      }
    }
    ctx.putImageData(frame, 0, 0);
    drawOverlay(ctx, width, height, density, scale, cy, sy, cp, sp);
  };
}

function drawOverlay(ctx: CanvasRenderingContext2D, width: number, height: number, density: number,
  scale: number, cy: number, sy: number, cp: number, sp: number) {
  ctx.save();
  ctx.scale(density, density);
  ctx.font = "12px system-ui";
  ctx.lineWidth = 1.5;
  const baseline = height / density - 17;
  const ox = 42, oy = baseline - 21;
  function axis(x: number, y: number, name: string, color: string) {
    ctx.beginPath(); ctx.moveTo(ox, oy); ctx.lineTo(ox + 20 * x, oy + 20 * y);
    ctx.strokeStyle = color; ctx.stroke();
    ctx.fillStyle = color; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.fillText(name, ox + 30 * x, oy + 30 * y);
  }
  axis(-cy, sp * sy, "R", "#f2a99e");
  axis(sy, sp * cy, "A", "#a9d6ad");
  axis(0, -cp, "S", "#a4c3f5");
  const idealMM = 80 * density / scale;
  const power = 10 ** Math.floor(Math.log10(idealMM));
  const step = idealMM / power;
  const mm = (step >= 5 ? 5 : step >= 2 ? 2 : 1) * power;
  const right = width / density - 18, left = right - mm * scale / density;
  ctx.beginPath(); ctx.moveTo(left, baseline - 4); ctx.lineTo(left, baseline);
  ctx.lineTo(right, baseline); ctx.lineTo(right, baseline - 4);
  ctx.strokeStyle = ctx.fillStyle = "#e2e7eb";
  ctx.stroke(); ctx.textAlign = "right"; ctx.textBaseline = "bottom";
  ctx.fillText(Number(mm.toPrecision(3)) + " mm", right, baseline - 6);
  ctx.restore();
}

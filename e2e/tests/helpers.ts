import { expect, type APIRequestContext, type Page } from "@playwright/test";
import path from "node:path";

export const SHOTS = path.resolve(__dirname, "../../docs/screenshots");
export const TEACHER = { "X-Demo-Role": "teacher" };

export interface View { scale: number; ox: number; oy: number; w: number; h: number; matrix: number[] }

export async function getView(page: Page): Promise<View> {
  const canvas = page.getByTestId("slice-canvas").first();
  await expect(canvas).toHaveAttribute("data-view", /scale/);
  return JSON.parse((await canvas.getAttribute("data-view"))!);
}

/** 图像像素中心 -> 页面坐标（用于在指定像素上绘制） */
export async function toClient(page: Page, x: number, y: number) {
  const v = await getView(page);
  const box = (await page.getByTestId("slice-canvas").first().boundingBox())!;
  const [a,b,c,d,e,f]=v.matrix;
  return { x: box.x + a*(x+.5) + c*(y+.5) + e, y: box.y + b*(x+.5) + d*(y+.5) + f };
}

export function decode(b64: string): Uint8Array {
  return new Uint8Array(Buffer.from(b64, "base64"));
}

export function dice(a: Uint8Array, b: Uint8Array) {
  let tp = 0, sa = 0, sb = 0;
  for (let i = 0; i < a.length; i++) { tp += a[i] & b[i]; sa += a[i]; sb += b[i]; }
  return sa + sb === 0 ? 1 : (2 * tp) / (sa + sb);
}

/** 用教师接口取得标准答案作为测试判定依据（学生界面不会拿到这些数据） */
export async function answerMask(req: APIRequestContext, exId: number, si: number) {
  const r = await req.get(`/api/admin/exercises/${exId}/preview/${si}`, { headers: TEACHER });
  expect(r.ok()).toBeTruthy();
  const j = await r.json();
  return { mask: decode(j.answer_mask), w: j.width as number, h: j.height as number };
}

/** 逐行把标准区域"描"出来：每一行从最左到最右画一笔（1 像素笔刷） */
export function rowsToStrokes(mask: Uint8Array, w: number, h: number) {
  const strokes: { y: number; x0: number; x1: number }[] = [];
  for (let y = 0; y < h; y++) {
    let x0 = -1, x1 = -1;
    for (let x = 0; x < w; x++) if (mask[y * w + x]) { if (x0 < 0) x0 = x; x1 = x; }
    if (x0 >= 0) strokes.push({ y, x0, x1 });
  }
  return strokes;
}

export async function drawStrokesMouse(page: Page, strokes: { y: number; x0: number; x1: number }[]) {
  for (const s of strokes) {
    const a = await toClient(page, s.x0, s.y);
    const b = await toClient(page, s.x1, s.y);
    await page.mouse.move(a.x, a.y);
    await page.mouse.down();
    await page.mouse.move(b.x, b.y, { steps: Math.max(2, s.x1 - s.x0) });
    await page.mouse.up();
  }
}

export async function attemptMask(req: APIRequestContext, attemptId: number, si: number) {
  const st = await (await req.get(`/api/attempts/${attemptId}`)).json();
  const m = st.masks.find((x: { slice_index: number }) => x.slice_index === si);
  return m ? decode(m.mask) : null;
}

export async function waitSaved(page: Page) {
  await expect(page.locator(".save-ok")).toContainText("草稿已保存", { timeout: 15_000 });
}

export function countOnesOf(m: Uint8Array) {
  let n = 0;
  for (const v of m) n += v;
  return n;
}

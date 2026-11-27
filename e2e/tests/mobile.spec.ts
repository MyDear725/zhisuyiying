// 约 390px 宽手机：布局、触屏单指绘制（不滚动页面）、双指缩放、提交与结果
import { expect, test, type CDPSession, type Page } from "@playwright/test";
import { SHOTS, answerMask, attemptMask, dice, getView, rowsToStrokes, toClient } from "./helpers";

async function touchStroke(cdp: CDPSession, pts: { x: number; y: number }[]) {
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: pts[0].x, y: pts[0].y, id: 1 }] });
  for (const p of pts.slice(1)) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: p.x, y: p.y, id: 1 }] });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

async function pinch(cdp: CDPSession, cx: number, cy: number, d0: number, d1: number) {
  const steps = 8;
  const pts = (d: number) => [{ x: cx - d / 2, y: cy, id: 1 }, { x: cx + d / 2, y: cy, id: 2 }];
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: pts(d0) });
  for (let i = 1; i <= steps; i++) await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: pts(d0 + ((d1 - d0) * i) / steps) });
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

async function noHorizontalOverflow(page: Page) {
  const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(over).toBeLessThanOrEqual(1);
}

test("mobile 390px layout and touch drawing", async ({ page, request }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const cdp = await page.context().newCDPSession(page);

  await page.goto("/");
  await page.getByRole("button", { name: "进入工作台" }).tap();
  await expect(page).toHaveURL(/\/home$/);
  await expect(page.locator(".hero-frame img")).toBeVisible();
  await expect(page.locator(".chroma-media img")).toHaveCount(6);
  // 触屏上不启用灰度聚光遮罩
  await expect(page.locator(".chroma-overlay")).toHaveCount(0);
  await noHorizontalOverflow(page);
  await page.screenshot({ path: `${SHOTS}/20_home_mobile.png`, fullPage: true });
  // 目录抽屉
  await page.getByLabel("打开目录").tap();
  await expect(page.locator(".sidebar")).toBeInViewport({ ratio: 0.99 });
  await page.waitForTimeout(400); // 等待滑入动画结束
  await page.screenshot({ path: `${SHOTS}/25_menu_mobile.png` });
  await page.getByRole("link", { name: "练习题库" }).first().tap();
  await expect(page).toHaveURL(/\/bank$/);
  await expect(page.locator(".sidebar")).not.toBeInViewport();

  // 人体部位导航与参考库卡片堆叠（手机）
  await page.goto("/atlas");
  await expect(page.locator(".imenu-canvas")).toBeVisible();
  await page.getByTestId("region-thorax").tap();
  await expect(page.getByTestId("imenu-title")).toContainText("左心房", { timeout: 10_000 });
  await noHorizontalOverflow(page);
  await page.waitForTimeout(1200);
  await page.screenshot({ path: `${SHOTS}/26_atlas_mobile.png` });
  await page.goto("/reference");
  await expect(page.getByTestId("cardswap-front")).toBeVisible();
  await noHorizontalOverflow(page);
  await page.waitForTimeout(600);
  await page.screenshot({ path: `${SHOTS}/27_reference_mobile.png` });

  await page.goto("/bank");
  await expect(page.getByTestId("exercise-card").nth(1)).toBeVisible();
  await page.waitForLoadState("networkidle");
  await noHorizontalOverflow(page);
  await page.screenshot({ path: `${SHOTS}/21_bank_mobile.png`, fullPage: false });

  const attemptResp = page.waitForResponse((r) => /\/api\/exercises\/\d+\/attempts$/.test(r.url()) && r.request().method() === "POST");
  await page.getByTestId("exercise-card").nth(1).locator("a.ex-thumb").click();
  const attempt = await (await attemptResp).json();
  const exId: number = attempt.exercise_id;
  const ex = await (await request.get(`/api/exercises/${exId}`)).json();
  const t0 = ex.target_slices[0] as number;
  await expect(page.getByTestId("workbench")).toBeVisible();
  await noHorizontalOverflow(page);
  const canvas = page.getByTestId("slice-canvas");
  await canvas.scrollIntoViewIfNeeded();

  // 双指缩放
  const v0 = await getView(page);
  const box = (await canvas.boundingBox())!;
  await pinch(cdp, box.x + box.width / 2, box.y + box.height / 2, 60, 150);
  const v1 = await getView(page);
  console.log(`pinch scale ${v0.scale.toFixed(2)} -> ${v1.scale.toFixed(2)}`);
  expect(v1.scale).toBeGreaterThan(v0.scale * 1.5);
  // 双指手势不应产生笔迹
  await expect(page.getByTestId(`target-${t0}`)).toContainText("未画");

  // 单指绘制：沿标准区域逐行描绘；页面不应滚动
  await page.getByRole("button", { name: "适应窗口" }).click();
  await page.getByLabel("笔刷直径", { exact: false }).fill("1");
  await canvas.scrollIntoViewIfNeeded();
  const scrollBefore = await page.evaluate(() => window.scrollY);
  const g = await answerMask(request, exId, t0);
  for (const s of rowsToStrokes(g.mask, g.w, g.h)) {
    const a = await toClient(page, s.x0, s.y);
    const b = await toClient(page, s.x1, s.y);
    const n = Math.max(2, s.x1 - s.x0);
    await touchStroke(cdp, Array.from({ length: n + 1 }, (_, i) => ({ x: a.x + ((b.x - a.x) * i) / n, y: a.y })));
  }
  expect(await page.evaluate(() => window.scrollY)).toBe(scrollBefore);
  await expect.poll(async () => dice((await attemptMask(request, attempt.id, t0)) ?? new Uint8Array(g.mask.length), g.mask), { timeout: 20_000 }).toBeGreaterThan(0.9);
  const m = (await attemptMask(request, attempt.id, t0))!;
  const d = dice(m, g.mask);
  console.log(`mobile touch drawing dice = ${d.toFixed(3)}`);
  expect(d).toBeGreaterThan(0.9);
  await page.screenshot({ path: `${SHOTS}/22_workbench_mobile.png`, fullPage: false });
  await page.getByTestId("hint-1").scrollIntoViewIfNeeded();
  await page.getByTestId("hint-1").tap();
  await page.getByTestId("hint-2").tap();
  await expect(page.getByTestId("ref-panel")).toBeVisible();
  await page.waitForTimeout(300);
  await page.getByTestId("ref-panel").screenshot({ path: `${SHOTS}/23_reference_mobile.png` });

  // 草稿恢复：刷新页面后笔迹仍在
  await page.reload();
  await expect(page.locator(".notice")).toContainText("已恢复");
  await expect(page.getByTestId(`target-${t0}`)).toContainText("已画");

  await page.getByRole("slider", { name: "提交答案", exact: true }).press("End");
  await page.getByTestId("confirm-submit").tap();
  await expect(page.getByTestId("result-page")).toBeVisible();
  await noHorizontalOverflow(page);
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${SHOTS}/24_result_mobile.png`, fullPage: true });
  expect(errors).toEqual([]);
});

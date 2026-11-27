// 桌面端完整学习流程：题库 → 真实切片 → 缩放/平移后绘制 → 撤销 → 参考 → 提交 → 叠加结果 → 错题本 → 再练
import { expect, test } from "@playwright/test";
import { SHOTS, answerMask, attemptMask, countOnesOf, dice, drawStrokesMouse, getView, rowsToStrokes, toClient } from "./helpers";

test("desktop full learning flow", async ({ page, request }) => {
  const consoleErrors: string[] = [];
  page.on("pageerror", (e) => consoleErrors.push(e.message));

  // 1. 首页空状态（统计来自真实记录）
  await page.goto("/");
  await page.getByRole("button", { name: "进入工作台" }).click();
  await expect(page).toHaveURL(/\/home$/);
  await expect(page.getByText("还没有练习记录")).toBeVisible();
  await expect(page.locator(".hero-frame img")).toBeVisible();
  await expect(page.locator(".chroma-media img")).toHaveCount(6);
  await page.screenshot({ path: `${SHOTS}/01_home_empty_desktop.png`, fullPage: true });
  // 聚光灯色彩网格：指针附近显示彩色
  const grid = (await page.locator(".chroma-grid").boundingBox())!;
  await page.locator(".chroma-grid").scrollIntoViewIfNeeded();
  const g2 = (await page.locator(".chroma-grid").boundingBox())!;
  await page.mouse.move(g2.x + g2.width * 0.5, g2.y + g2.height * 0.3, { steps: 8 });
  await page.waitForTimeout(900);
  await expect(page.locator(".chroma-fade")).toHaveCSS("opacity", "0");
  await page.screenshot({ path: `${SHOTS}/14_home_spotlight_desktop.png` });
  expect(grid.width).toBeGreaterThan(600);
  await page.evaluate(() => window.scrollTo(0, 0));

  // 2. 题库
  await page.getByRole("link", { name: /开始练习/ }).click();
  await expect(page.getByTestId("exercise-card").first()).toBeVisible();
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: `${SHOTS}/02_bank_desktop.png`, fullPage: false });

  // 3. 打开第一题（真实切片）
  const attemptResp = page.waitForResponse((r) => /\/api\/exercises\/\d+\/attempts$/.test(r.url()) && r.request().method() === "POST");
  await page.getByTestId("exercise-card").first().locator("a.ex-thumb").click();
  const attempt = await (await attemptResp).json();
  const exId: number = attempt.exercise_id;
  const ex = await (await request.get(`/api/exercises/${exId}`)).json();
  const [t0, t1, t2] = ex.target_slices as number[];
  await expect(page.getByTestId("workbench")).toBeVisible();
  const v0 = await getView(page);
  expect(v0.w).toBe(ex.width);
  expect(v0.h).toBe(ex.height);

  // 3a. 缩放 + 平移后再绘制，验证笔迹与原始像素对应
  await page.getByRole("button", { name: "放大" }).click();
  await page.getByRole("button", { name: "放大" }).click();
  await page.getByRole("radio", { name: "平移", exact: true }).click();
  const box = (await page.getByTestId("slice-canvas").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 - 60, box.y + box.height / 2 + 25, { steps: 5 });
  await page.mouse.up();
  const v1 = await getView(page);
  expect(v1.scale).toBeGreaterThan(v0.scale * 1.4);
  await page.getByRole("radio", { name: "画笔" }).click();
  await page.getByLabel("笔刷直径", { exact: false }).fill("1");
  const gt0 = await answerMask(request, exId, t0);
  await drawStrokesMouse(page, rowsToStrokes(gt0.mask, gt0.w, gt0.h));
  // 等待自动保存完成（以服务器端保存的掩膜为准）
  await expect.poll(async () => dice((await attemptMask(request, attempt.id, t0)) ?? new Uint8Array(gt0.mask.length), gt0.mask), { timeout: 20_000 }).toBeGreaterThan(0.9);
  const m0 = (await attemptMask(request, attempt.id, t0))!;
  const d0 = dice(m0, gt0.mask);
  console.log(`slice ${t0}: dice after zoom+pan drawing = ${d0.toFixed(3)}`);
  expect(d0).toBeGreaterThan(0.9);

  // 3b. 撤销 / 重做：画一笔多余的线，撤销后像素数恢复
  const before = countOnesOf(m0);
  await page.getByRole("button", { name: "适应窗口" }).click();
  const vf = await getView(page);
  const far = await toClient(page, 1, 1);
  await page.mouse.move(far.x, far.y);
  await page.mouse.down();
  await page.mouse.move(far.x + vf.scale * 3, far.y, { steps: 4 });
  await page.mouse.up();
  await expect(page.getByTestId(`target-${t0}`)).not.toContainText(`已画 ${before}px`);
  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByTestId(`target-${t0}`)).toContainText(`已画 ${before}px`);
  await page.keyboard.press("ControlOrMeta+Shift+z");
  await expect(page.getByTestId(`target-${t0}`)).not.toContainText(`已画 ${before}px`);
  await page.keyboard.press("ControlOrMeta+z");
  await expect(page.getByTestId(`target-${t0}`)).toContainText(`已画 ${before}px`);

  // 3c. 切换切片：新切片不继承上一张的掩膜；窗口尺寸变化后坐标仍准确
  await page.getByTestId(`target-${t1}`).click();
  await expect(page.locator(".current-badge")).toContainText(`x = ${t1}`);
  await expect(page.getByTestId(`target-${t1}`)).toContainText("未画");
  await page.setViewportSize({ width: 1100, height: 800 });
  await page.waitForTimeout(300);
  const gt1 = await answerMask(request, exId, t1);
  await drawStrokesMouse(page, rowsToStrokes(gt1.mask, gt1.w, gt1.h));
  await expect.poll(async () => dice((await attemptMask(request, attempt.id, t1)) ?? new Uint8Array(gt1.mask.length), gt1.mask), { timeout: 20_000 }).toBeGreaterThan(0.9);
  const m1 = (await attemptMask(request, attempt.id, t1))!;
  console.log(`slice ${t1}: dice after resize = ${dice(m1, gt1.mask).toFixed(3)}`);
  expect(dice(m1, gt1.mask)).toBeGreaterThan(0.9);
  expect(dice((await attemptMask(request, attempt.id, t0))!, gt0.mask)).toBeCloseTo(d0, 5); // 上一张未被改动
  await page.setViewportSize({ width: 1366, height: 860 });

  // 3d. 亮度/对比度
  await page.locator("details.wl summary").click();
  await page.locator("details.wl input[type=range]").nth(1).fill("40");
  await expect(page.locator("details.wl")).toContainText("窗宽（对比度）：40");
  await page.getByRole("button", { name: "恢复默认" }).click();
  await expect(page.locator("details.wl")).not.toContainText("窗宽（对比度）：40");

  // 4. 分级提示：相似切片 → 参考轮廓 → 观察要点
  await page.getByTestId("hint-1").click();
  await expect(page.getByTestId("ref-panel")).toContainText("不是当前题目的答案");
  await page.getByTestId("hint-2").click();
  await expect(page.getByText("显示参考轮廓")).toBeVisible();
  await page.getByTestId("hint-3").click();
  await expect(page.getByTestId("teaching-note")).toContainText("观察要点");
  await page.getByRole("button", { name: "适应窗口" }).click();
  await page.screenshot({ path: `${SHOTS}/03_workbench_desktop.png`, fullPage: false });
  await page.getByTestId("ref-panel").evaluate((el) => el.scrollIntoView({ block: "start" }));
  await page.mouse.wheel(0, -60);
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${SHOTS}/04_reference_hints_desktop.png`, fullPage: false });

  // 5. 提交：t2 未画，确认框提示
  await page.getByRole("slider", { name: "提交答案", exact: true }).press("End");
  await expect(page.getByRole("dialog")).toContainText(`x=${t2}`);
  await page.getByTestId("confirm-submit").click();
  await expect(page.getByTestId("result-page")).toBeVisible();
  await expect(page.getByTestId("dice")).toHaveText(/0\.\d\d/);
  await expect(page.getByTestId("feedback")).toContainText("未勾画");
  await expect(page.getByText("辅助作答（最高提示三）").first()).toBeVisible();
  await expect(page.getByTestId(`result-slice-${t2}`)).toContainText("未勾画");
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${SHOTS}/05_result_desktop.png`, fullPage: true });

  // 6. 加入错题本
  await page.getByTestId("toggle-mistake").click();
  await expect(page.getByTestId("toggle-mistake")).toHaveText("移出错题本");

  // 7. 再练一次（新作答，不含旧掩膜），自主完成全部目标切片
  const att2Resp = page.waitForResponse((r) => /\/api\/exercises\/\d+\/attempts$/.test(r.url()) && r.request().method() === "POST" && r.status() === 200);
  await page.getByTestId("retry").click();
  await att2Resp;
  await expect(page.getByTestId("workbench")).toContainText("第 2 次作答");
  for (const t of [t0, t1, t2]) await expect(page.getByTestId(`target-${t}`)).toContainText("未画");
  await page.getByLabel("笔刷直径", { exact: false }).fill("1");
  for (const t of [t0, t1, t2]) {
    await page.getByTestId(`target-${t}`).click();
    await expect(page.locator(".current-badge")).toContainText(`x = ${t}`);
    const g = await answerMask(request, exId, t);
    await drawStrokesMouse(page, rowsToStrokes(g.mask, g.w, g.h));
  }
  await page.getByRole("slider", { name: "提交答案", exact: true }).press("End");
  await expect(page.getByRole("dialog")).toContainText("均已勾画");
  await page.getByTestId("confirm-submit").click();
  await expect(page.getByTestId("result-page")).toBeVisible();
  const dice2 = Number(await page.getByTestId("dice").textContent());
  expect(dice2).toBeGreaterThan(0.85);
  await expect(page.getByText("自主作答").first()).toBeVisible();

  // 8. 错题复习、学习记录、前后对比
  await page.getByRole("link", { name: "错题复习" }).click();
  await expect(page.getByTestId("mistake-table")).toContainText(ex.case_id);
  await expect(page.getByText("推荐理由").first()).toBeVisible();
  await page.screenshot({ path: `${SHOTS}/06_review_desktop.png`, fullPage: true });
  await page.goto(`/history?exercise=${exId}`);
  await expect(page.getByTestId("history-table").locator("tbody tr")).toHaveCount(2);
  await page.screenshot({ path: `${SHOTS}/07_history_desktop.png`, fullPage: true });
  await page.getByTestId("compare-first-last").click();
  await expect(page.getByTestId("compare-page")).toContainText("Dice 变化");
  await page.waitForTimeout(500);
  await page.screenshot({ path: `${SHOTS}/08_compare_desktop.png`, fullPage: true });

  // 9. 首页统计来自真实记录
  await page.goto("/home");
  await expect(page.locator(".stat").first()).toContainText("2");
  await expect(page.locator(".chroma-media img")).toHaveCount(6);
  await page.screenshot({ path: `${SHOTS}/09_home_stats_desktop.png`, fullPage: true });

  // 10. 学习参考库（可看标准轮廓）
  await page.goto("/reference");
  await page.locator(".ref-list-card").first().click();
  await expect(page.getByTestId("ref-slice")).toBeVisible();
  await page.getByRole("button", { name: "查找相似参考切片" }).click();
  await expect(page.locator(".ref-card").first()).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOTS}/10_reference_library_desktop.png`, fullPage: true });

  // 10b. 卡片堆叠：换一张 → 点击最前面的卡片打开病例；病例档案文件夹：打开 → 放大纸张 → 在查看器中打开该切片
  await page.goto("/reference");
  const front = page.getByTestId("cardswap-front");
  await expect(front).toBeVisible();
  const f1 = (await front.locator("strong").textContent())!;
  await page.getByTestId("cardswap-next").click();
  await expect(front.locator("strong")).not.toHaveText(f1);
  await page.waitForTimeout(900);
  await page.screenshot({ path: `${SHOTS}/15_reference_cardswap_desktop.png` });
  const f2 = (await front.locator("strong").textContent())!;
  await front.click();
  await expect(page).toHaveURL(new RegExp(`/reference/${f2}$`));
  await expect(page.getByTestId("folder-paper-3")).toBeAttached();
  await page.waitForTimeout(1800); // 等待文件夹开场动画（打开再合上）结束
  await page.getByTestId("folder-toggle").click();
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${SHOTS}/16_reference_folder_desktop.png` });
  await page.getByTestId("folder-paper-3").click();
  const dlg = page.getByRole("dialog");
  await expect(dlg).toBeVisible();
  const paperTitle = (await dlg.locator("strong").first().textContent())!;
  await page.getByTestId("folder-action").click();
  await expect(dlg).toBeHidden();
  await expect(page.getByTestId("ref-slice")).toContainText(paperTitle);

  // 10c. 人体部位导航：按区域聚焦 → 信息面板 → 进入已接入的数据集
  await page.goto("/atlas");
  const canvas = page.locator(".imenu-canvas");
  await expect(canvas).toBeVisible();
  await expect(page.locator('[data-testid^="imenu-focus-"]')).toHaveCount(10);
  const cb = (await canvas.boundingBox())!;
  await page.mouse.move(cb.x + cb.width / 2, cb.y + cb.height / 2);
  await page.mouse.down();
  await page.mouse.move(cb.x + cb.width / 2 + 180, cb.y + cb.height / 2 + 60, { steps: 12 });
  await page.mouse.up();
  await page.getByTestId("region-thorax").click();
  await expect(page.getByTestId("imenu-title")).toContainText("左心房", { timeout: 10_000 });
  await expect(page.getByTestId("atlas-detail")).toContainText("init_data.py --dataset msd_task02_heart");
  await page.waitForTimeout(1500);
  await page.screenshot({ path: `${SHOTS}/17_atlas_desktop.png` });
  await page.getByTestId("region-head").click();
  await expect(page.getByTestId("imenu-title")).toContainText("海马", { timeout: 10_000 });
  await page.waitForTimeout(800);
  await page.getByTestId("imenu-go").click();
  await expect(page).toHaveURL(/\/bank\?dataset=msd_task04_hippocampus/);
  await expect(page.getByTestId("exercise-card").first()).toBeVisible();

  // 11. 教师：导入状态、候选标签生成与审核
  await page.getByRole("navigation", { name: "演示角色" }).getByRole("button", { name: "教师", exact: true }).click();
  await page.goto("/admin");
  await page.getByRole("tab", { name: "数据导入状态" }).click();
  await expect(page.getByTestId("import-status")).toContainText("有效 260 对");
  await page.screenshot({ path: `${SHOTS}/11_admin_import_desktop.png`, fullPage: true });
  // 数据集目录与注册新数据集（错误配置被拒绝并列出问题；合法配置注册后显示导入命令）
  await page.getByRole("tab", { name: "数据集" }).click();
  await expect(page.getByTestId("datasets-table")).toContainText("已接入");
  await expect(page.getByTestId("datasets-table")).toContainText("配置就绪");
  await page.getByTestId("spec-input").fill(JSON.stringify({ id: "Bad ID", plane: "oblique" }));
  await page.getByTestId("register-dataset").click();
  await expect(page.getByTestId("register-msg")).toContainText("不合法");
  await page.getByTestId("spec-input").fill(JSON.stringify({
    id: "e2e_kidney_demo", format: "nifti_folder",
    dataset: { name: "E2E 示例（仅注册）", local_dir: "/nonexistent/e2e", allowed_label_values: [0, 1], label_names: { 0: "背景", 1: "肾脏" }, license: "示例" },
    training_target: { id: "kidney", name: "肾脏", foreground_labels: [1] }, plane: "axial",
  }));
  await page.getByTestId("register-dataset").click();
  await expect(page.getByTestId("register-msg")).toContainText("init_data.py --dataset e2e_kidney_demo");
  await expect(page.getByTestId("datasets-table")).toContainText("e2e_kidney_demo");
  await page.screenshot({ path: `${SHOTS}/18_admin_datasets_desktop.png`, fullPage: true });
  await page.getByRole("tab", { name: "标签与候选审核" }).click();
  await page.getByLabel("病例编号").fill(ex.case_id);
  await page.getByTestId("load-case").click();
  await expect(page.getByTestId("label-table")).toContainText("数据集原始标注");
  await page.getByTestId("gen-candidate").click();
  await expect(page.getByTestId("label-table")).toContainText("待复核", { timeout: 30_000 });
  await expect(page.getByTestId("label-editor")).toContainText("与数据集标注 Dice");
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOTS}/12_admin_candidate_desktop.png`, fullPage: true });
  await page.getByTestId("approve").click();
  await expect(page.getByTestId("label-table")).toContainText("复核确认标注");
  await page.getByRole("tab", { name: "题目管理" }).click();
  await page.getByTestId(`edit-ex-${exId}`).click();
  await expect(page.getByTestId("teaching-note-input")).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${SHOTS}/13_admin_exercises_desktop.png`, fullPage: false });
  await page.getByRole("navigation", { name: "演示角色" }).getByRole("button", { name: "学生", exact: true }).click();

  expect(consoleErrors).toEqual([]);
});

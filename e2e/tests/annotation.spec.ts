import { test, expect } from "@playwright/test";
import { toClient, getView } from "./helpers";

test("OASIS real MedSAM: open, box, edit, finish, download", async ({ page }) => {
  const errors: string[] = []; page.on("pageerror", e => errors.push(e.message));
  await page.goto("/");
  await expect(page.getByRole("heading", {name:"今天，想标注哪一例？"})).toBeVisible();
  await expect(page.getByText("25 例可标注", {exact:false})).toBeVisible();
  await page.screenshot({path:"results/guided-home.png",fullPage:true});
  await page.getByRole("button",{name:"开始标注 →"}).click();
  const canvas=page.getByTestId("slice-canvas").first();
  await expect(canvas).toBeVisible();
  await expect(canvas).toHaveAttribute("data-view",/scale/);
  await canvas.scrollIntoViewIfNeeded();
  const v=await getView(page);
  const a=await toClient(page,v.w*.25,v.h*.25), b=await toClient(page,v.w*.75,v.h*.75);
  const response=page.waitForResponse(r=>r.url().endsWith("/medsam")&&r.request().method()==="POST");
  await page.mouse.move(a.x,a.y);await page.mouse.down();await page.mouse.move(b.x,b.y,{steps:8});await page.mouse.up();
  const result=await response;expect(result.ok()).toBeTruthy();
  const prediction=await result.json();expect(prediction.method).toBe("medsam_box_v1");expect(prediction.foreground_pixels).toBeGreaterThan(0);
  expect(prediction.checkpoint_sha256).toMatch(/^[a-f0-9]{64}$/);expect(prediction.device).toBe("cuda");
  await expect(page.getByRole("status")).toContainText("MedSAM 已完成勾画",{timeout:60000});
  await page.screenshot({path:"results/guided-editor.png",fullPage:true});
  await page.getByRole("button",{name:"画笔",exact:true}).click();
  await page.mouse.move(a.x,a.y);await page.mouse.down();await page.mouse.move(a.x+12,a.y+4,{steps:4});await page.mouse.up();
  await expect(page.getByText("有修改 · 完成时自动保存")).toBeVisible();
  await page.getByRole("button",{name:"完成这次标注"}).click();
  await expect(page.getByRole("button",{name:"下载标注文件"})).toBeEnabled();
  const dl=page.waitForEvent("download");await page.getByRole("button",{name:"下载标注文件"}).click();
  expect((await dl).suggestedFilename()).toMatch(/^oasis_.*_annotation.zip$/);
  await page.screenshot({path:"results/guided-finished.png",fullPage:true});
  expect(errors).toEqual([]);
});

test("mobile, assistant choice and retained records",async({page})=>{
  await page.setViewportSize({width:390,height:844});await page.goto("/annotation");
  await expect(page.getByRole("button",{name:"开始标注 →"})).toBeEnabled();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:"results/guided-mobile.png",fullPage:true});
  await page.goto("/assistant");await page.getByRole("button",{name:"试一试"}).click();
  await expect(page.locator(".guide-message")).toContainText("框选工具");
  await expect(page.getByText("Bi-JROS",{exact:true})).toBeVisible();
  await page.goto("/annotation?tab=records");await expect(page.locator(".record-card").first()).toBeVisible();
  await page.goto("/history");await expect(page.locator("main")).toContainText("记录");
});

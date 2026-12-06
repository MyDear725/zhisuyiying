import { expect, test, type Page } from "@playwright/test";
import { existsSync, writeFileSync } from "node:fs";
import path from "node:path";
import { createHash } from "node:crypto";
import { TEACHER, toClient } from "./helpers";

const imagePath=process.env.E2E_HIPPOCAMPUS_MRI ?? path.resolve(__dirname,
  "../../data/raw/extracted/Task04_Hippocampus/imagesTr/hippocampus_001.nii.gz");
const digest=(bytes:Buffer)=>createHash("sha256").update(bytes).digest("hex");

async function drawBox(page:Page,x0:number,y0:number,x1:number,y1:number) {
  await page.getByTestId("slice-canvas").scrollIntoViewIfNeeded();
  const a=await toClient(page,x0,y0),b=await toClient(page,x1-1,y1-1);
  await page.mouse.move(a.x,a.y);await page.mouse.down();await page.mouse.move(b.x,b.y,{steps:8});await page.mouse.up();
}

test("real MSD MRI import, region review, independent neighbor acceptance, restore and export",async({page},info)=>{
  test.skip(!existsSync(imagePath),"Set E2E_HIPPOCAMPUS_MRI to MSD hippocampus_001.nii.gz on the isolated test server.");
  test.setTimeout(120_000);
  const errors:string[]=[];page.on("pageerror",err=>errors.push(err.message));
  const action=(name:string)=>page.getByRole("button",{name,exact:true});
  await page.goto("/annotation");
  await page.getByLabel("标注任务").selectOption("msd_task04_hippocampus");
  const file=page.locator("input[type=file]");
  if(!await file.isVisible())await page.getByText("导入目标影像",{exact:true}).click();
  await file.setInputFiles(imagePath);
  const upload=page.waitForResponse(r=>r.url().endsWith("/cases/import-target"));
  await action("导入影像").click();const imported=await upload;
  expect(imported.ok(),await imported.text()).toBeTruthy();
  const {case_id}=await imported.json();
  await expect(page.getByLabel("选择病例")).toHaveValue(case_id);
  await page.getByLabel("切面",{exact:true}).selectOption("sagittal");
  await page.getByLabel("目标类别").selectOption("1");
  await page.getByRole("radio",{name:/区域生长/}).check();
  await drawBox(page,17,25,25,33);
  const seed=await toClient(page,21,29);await page.mouse.click(seed.x,seed.y);
  await action("生成分割初稿").click();
  await expect(page.getByRole("heading",{name:"单框纠错"})).toBeVisible({timeout:45_000});
  const version=new URL(page.url()).searchParams.get("imaging_version")!;
  const base="/api/admin/imaging/versions/"+version;
  const frame=async(i:number)=> {
    const res=await page.request.get("/api/admin/imaging/frame",{params:{case_id,task_id:"msd_task04_hippocampus",
      plane:"sagittal",slice_index:i,label_value:1,label_version_id:version},headers:TEACHER});
    expect(res.ok(),await res.text()).toBeTruthy();return await res.json();
  };
  const center=17;
  const initial=await frame(center);
  const neighborInitial=await frame(center+1);
  expect(initial.slice_index).toBe(center);expect(initial.revision).toBe(0);
  expect(Buffer.from(initial.mask,"base64").some(Boolean)).toBeTruthy();
  await page.getByLabel("用自己的话说明意图").fill("这块少了一块");
  await action("本地解析意图").click();
  await expect(action("补漏标")).toHaveAttribute("aria-pressed","true");
  const response=page.waitForResponse(r=>r.url().endsWith("/corrections/preview"));
  await drawBox(page,16,24,26,34);
  const preview=await response; expect(preview.ok(),await preview.text()).toBeTruthy();
  const proposed=await preview.json();expect(proposed.run_mode).toBe("local");
  expect(proposed.tool_receipts.length).toBeGreaterThan(0);
  const decisions=[];
  // Fixed geometric prompts selected from the image alone exercise partial acceptance on both slices.
  // Neither the review service nor this test uses a reference label to obtain these candidates.
  async function choose(keep:number) {
    const regions=page.getByRole("checkbox",{name:/区域 \d/});
    await expect(regions.first()).toBeVisible();
    const enabled=await regions.evaluateAll(inputs=>inputs.flatMap((input,i)=>(input as HTMLInputElement).disabled?[]:[i]));
    expect(enabled.length).toBeGreaterThan(keep);
    for(const index of enabled.slice(keep))await regions.nth(index).uncheck();
    await expect(action("接受并保存本片修改")).toBeEnabled();
    return {available:enabled.length,accepted:keep,manual:false};
  }
  decisions.push(await choose(2));
  await page.screenshot({path:info.outputPath("real-mri-center-preview.png"),fullPage:true});
  const accept=page.waitForResponse(r=>r.url().endsWith("/corrections/accept"));
  await action("接受并保存本片修改").click();const saved=await accept;
  expect(saved.ok(),await saved.text()).toBeTruthy();const receipt=await saved.json();
  expect(receipt.mask_digest).toBe(digest(Buffer.from((await frame(center)).mask,"base64")));
  expect((await frame(center+1)).mask).toBe(neighborInitial.mask);

  const propagate=page.waitForResponse(r=>r.url().endsWith("/corrections/preview"));
  await action("预览后一邻片").click();
  const next=await propagate;expect(next.ok(),await next.text()).toBeTruthy();
  expect(next.request().postDataJSON()).toMatchObject({source_edit_id:receipt.edit_id,slice_index:center+1});
  expect((await frame(center+1)).revision).toBe(1);
  decisions.push(await choose(1));
  await page.screenshot({path:info.outputPath("real-mri-neighbor-selection.png"),fullPage:true});
  const acceptNext=page.waitForResponse(r=>r.url().endsWith("/corrections/accept"));
  await action("接受并保存本片修改").click();
  const nextSaved=await acceptNext;expect(nextSaved.ok(),await nextSaved.text()).toBeTruthy();
  expect((await frame(center+1)).revision).toBe(2);
  await page.reload();await expect(page.locator(".image-stage-top")).toContainText("第 19");
  await page.getByText(/修订历史与回退/).click();
  await page.getByLabel("历史修订").selectOption("0");await action("回退到所选修订").click();
  await expect.poll(async()=>(await frame(center)).revision).toBe(3);
  expect((await frame(center)).mask).toBe(initial.mask);
  expect((await frame(center+1)).mask).toBe(neighborInitial.mask);
  await action("完成这次标注").click();
  await action("继续修改 · 派生草稿").click();
  await expect(page.getByRole("heading",{name:"单框纠错"})).toBeVisible();
  expect(new URL(page.url()).searchParams.get("imaging_version")).not.toBe(version);
  const download=page.waitForEvent("download");await action("下载标注包（NIfTI）").click();
  expect((await download).suggestedFilename()).toMatch(/\.zip$/);
  await page.screenshot({path:info.outputPath("real-mri-reopened.png"),fullPage:true});
  const report=JSON.stringify({case_id,version,initial_revision:0,
    center_preview:proposed.preview_id,center_receipt:receipt,neighbor_receipt:await nextSaved.json(),decisions,
    restored_mask_digest:digest(Buffer.from(initial.mask,"base64")),errors},null,2);
  writeFileSync(info.outputPath("receipts.json"),report);
  await info.attach("receipts",{contentType:"application/json",body:report});
  expect(errors).toEqual([]);
});

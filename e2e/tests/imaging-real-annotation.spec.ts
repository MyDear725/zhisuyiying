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

async function openHippocampus(page:Page) {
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
  return case_id as string;
}

test("real MSD MRI import, region review, independent neighbor acceptance, restore and export",async({page},info)=>{
  test.skip(!existsSync(imagePath),"Set E2E_HIPPOCAMPUS_MRI to MSD hippocampus_001.nii.gz on the isolated test server.");
  test.setTimeout(120_000);
  const errors:string[]=[];page.on("pageerror",err=>errors.push(err.message));
  const action=(name:string)=>page.getByRole("button",{name,exact:true});
  const case_id=await openHippocampus(page);
  await drawBox(page,21,8,35,22);
  const seed=await toClient(page,28,15);await page.mouse.click(seed.x,seed.y);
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
  await drawBox(page,20,7,36,23);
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
    for(const index of enabled.slice(0,keep))await regions.nth(index).check();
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
  await page.reload();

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

test("multi-class MRI sends one region and manual seed per class and clears queued prompts on slice changes",async({page},info)=>{
  test.skip(!existsSync(imagePath),"Requires the registered real hippocampus_001.nii.gz fixture.");
  const caseId=await openHippocampus(page);
  const action=(name:string)=>page.getByRole("button",{name,exact:true});
  const queue=page.getByRole("list",{name:"已加入的类别"});
  async function mark(label:string,box:[number,number,number,number],x:number,y:number){
    await page.getByLabel("目标类别").selectOption(label);
    await action("绘制提示框").click();
    await drawBox(page,...box);
    const point=await toClient(page,x,y);await page.mouse.click(point.x,point.y);
    await action("加入此类选框/种子").click();
    await expect(action("移除类别 "+label)).toBeVisible();
  }
  await mark("1",[17,25,25,33],21,29);
  await action("下一片").click();
  await expect(queue).toHaveCount(0);
  await action("上一片").click();
  await mark("1",[17,25,25,33],21,29);
  await mark("2",[27,9,36,17],33,14);
  await action("移除类别 2").click();
  await expect(queue.getByRole("listitem")).toHaveCount(1);
  await mark("2",[27,9,36,17],33,14);
  const start=page.waitForRequest(req=>req.method()==="POST"&&req.url().endsWith("/segmentation/runs"));
  await action("生成分割初稿").click();
  const prompt=(await start).postDataJSON().prompt;
  expect(prompt).toEqual({plane:"sagittal",slice_index:17,regions:[
    {label_value:1,box:[17,25,25,33],foreground_points:[[21,29]]},
    {label_value:2,box:[27,9,36,17],foreground_points:[[33,14]]}]});
  await expect(page.getByRole("heading",{name:"单框纠错"})).toBeVisible();
  const version=new URL(page.url()).searchParams.get("imaging_version")!;
  const counts=[];
  for(const [label,x,y] of [[1,21,29],[2,33,14]]){
    const response=await page.request.get("/api/admin/imaging/frame",{headers:TEACHER,params:{
      case_id:caseId,task_id:"msd_task04_hippocampus",plane:"sagittal",slice_index:17,label_value:label,label_version_id:version}});
    expect(response.ok()).toBeTruthy();
    const f=await response.json();
    const bytes=Buffer.from(f.mask,"base64");
    expect(bytes[y*f.width+x]).toBe(1);counts.push(bytes.reduce((sum,n)=>sum+n,0));
    expect(f.coverage.target_ids).toEqual([1,2]);
  }
  await page.getByLabel("复核方式").selectOption("vision");
  const reused=page.waitForRequest(req=>req.method()==="POST"&&req.url().endsWith("/corrections/preview"));
  await action("用初稿的框复核").click();
  expect((await reused).postDataJSON()).toMatchObject({box:[27,9,36,17],slice_index:17,label_value:2,mode:"local",consent_external:false});
  await page.getByLabel("修正类别").selectOption("1");
  const firstClass=page.waitForRequest(req=>req.method()==="POST"&&req.url().endsWith("/corrections/preview"));
  await action("用初稿的框复核").click();
  expect((await firstClass).postDataJSON()).toMatchObject({box:[17,25,25,33],slice_index:17,label_value:1});
  await action("下一片").click();await expect(action("用初稿的框复核")).toHaveCount(0);
  writeFileSync(info.outputPath("multiclass.json"),JSON.stringify({case_id:caseId,version,prompt,counts},null,2));
});

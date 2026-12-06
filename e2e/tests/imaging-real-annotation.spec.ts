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

async function importHippocampus(page:Page) {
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
  return case_id as string;
}

test("draw from a blank MRI, save, reopen and erase without a segmentation model or a review box",async({page})=>{
  test.skip(!existsSync(imagePath),"Requires the sample hippocampus MRI on the isolated test server.");
  const requested:string[]=[];
  page.on("request",r=>{if(r.method()==="POST")requested.push(new URL(r.url()).pathname);});
  await page.route("**/api/admin/methods?**",r=>r.fulfill({json:{methods:[]}}));
  const caseId=await importHippocampus(page);
  const action=(name:string)=>page.getByRole("button",{name,exact:true});
  const created=page.waitForResponse(r=>r.url().endsWith("/imaging/manual-drafts"));
  await action("从空白手动勾画").click();
  const draft=await (await created).json();
  expect(draft).toMatchObject({case_id:caseId,method_id:"manual_drawing",revision:0});
  const params={case_id:caseId,task_id:"msd_task04_hippocampus",label_version_id:draft.label_version_id,plane:"sagittal",label_value:1};
  const frame=async(slice?:number,label=1)=>{
    const res=await page.request.get("/api/admin/imaging/frame",{headers:TEACHER,
      params:{...params,label_value:label,...(slice==null?{}:{slice_index:slice})}});
    expect(res.ok()).toBeTruthy();return await res.json();
  };
  const first=await frame();
  const index=first.slice_index;
  expect(Buffer.from(first.mask,"base64").some(Boolean)).toBeFalsy();
  const canvas=page.getByTestId("slice-canvas");
  await expect(canvas).toBeVisible();
  await action("画笔").click();
  const draw=async()=>{
    await canvas.scrollIntoViewIfNeeded();
    const a=await toClient(page,12,12),b=await toClient(page,18,12);
    await page.mouse.move(a.x,a.y);await page.mouse.down();await page.mouse.move(b.x,b.y,{steps:8});await page.mouse.up();
  };
  await draw();
  await expect(action("保存本片")).toBeEnabled();
  await expect(action("下一片")).toBeDisabled();
  expect((await frame(index)).revision).toBe(0);
  const save=async(name:string)=>{
    const saved=page.waitForResponse(r=>r.url().endsWith("/manual-edits") && r.request().method()==="POST");
    await action(name).click();const response=await saved;
    expect(response.ok(),await response.text()).toBeTruthy();
    return await response.json();
  };
  expect((await save("保存并下一片")).revision).toBe(1);
  await expect(page.getByLabel("切片编号")).toHaveValue(String(index+2));
  const persisted=await frame(index);
  expect(Buffer.from(persisted.mask,"base64").some(Boolean)).toBeTruthy();
  expect(Buffer.from((await frame(index,2)).mask,"base64").some(Boolean)).toBeFalsy();
  expect(Buffer.from((await frame(index+1)).mask,"base64").some(Boolean)).toBeFalsy();
  const sliceInput=page.getByLabel("切片编号");
  await sliceInput.fill(String(index+1));
  await sliceInput.press("Enter");
  await expect(page.locator(".image-stage-top")).toContainText("第 "+(index+1)+" /");
  await action("下一片").click();
  await expect(sliceInput).toHaveValue(String(index+2));
  await page.goto("/annotation?tab=records&imaging_version="+draft.label_version_id+"&plane=sagittal&label=1&slice="+(index+1));
  await expect(sliceInput).toHaveValue(String(index+1));
  await action("橡皮").click();await draw();
  expect((await save("保存本片")).revision).toBe(2);
  expect(Buffer.from((await frame(index)).mask,"base64").some(Boolean)).toBeFalsy();
  await action("闭合轮廓").click();
  await canvas.scrollIntoViewIfNeeded();
  const points=await Promise.all([[10,7],[22,7],[22,18],[10,18]].map(([x,y])=>toClient(page,x,y)));
  await page.mouse.move(points[0].x,points[0].y);
  await page.mouse.down();
  for(const point of points.slice(1))await page.mouse.move(point.x,point.y,{steps:6});
  await page.mouse.up();
  expect((await save("保存本片")).revision).toBe(3);
  const filled=await frame(index);
  expect(Buffer.from(filled.mask,"base64")[12*filled.width+15]).toBe(1);
  expect(requested.filter(p=>p.includes("/segmentation/") || p.endsWith("/corrections/preview"))).toEqual([]);
});

test("historical slice version on a real MSD MRI: region review, independent neighbor acceptance, restore and export",async({page},info)=>{
  test.skip(!existsSync(imagePath),"Set E2E_HIPPOCAMPUS_MRI to MSD hippocampus_001.nii.gz on the isolated test server.");
  test.setTimeout(120_000);
  const errors:string[]=[];page.on("pageerror",err=>errors.push(err.message));
  const action=(name:string)=>page.getByRole("button",{name,exact:true});
  const case_id=await importHippocampus(page);
  // Create a legacy ROI initial version through its compatibility endpoint. It only appears in the history UI.
  const created=await page.request.post("/api/admin/segmentation/runs",{headers:TEACHER,data:{
    task_id:"msd_task04_hippocampus",case_id,method_id:"seeded_region_growing",request_id:crypto.randomUUID(),
    prompt:{plane:"sagittal",slice_index:17,label_value:1,box:[21,8,35,22],seed_xy:[28,15]},
  }});
  expect(created.ok(),await created.text()).toBeTruthy();
  let run=await created.json();
  await expect.poll(async()=>{
    run=await (await page.request.get("/api/admin/segmentation/runs/"+run.run_id,{headers:TEACHER})).json();
    return run.status;
  }).toBe("succeeded");
  await page.goto("/annotation?"+new URLSearchParams({tab:"records",imaging_version:String(run.label_version_id),
    case:case_id,task:"msd_task04_hippocampus",method:"seeded_region_growing",plane:"sagittal",slice:"18",label:"1"}));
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

test("real whole-volume inference opens the editable version on its predicted class",async({page},info)=>{
  test.skip(!process.env.E2E_WHOLE_TASK || !process.env.E2E_WHOLE_METHOD,
    "Set E2E_WHOLE_TASK and E2E_WHOLE_METHOD (optionally E2E_WHOLE_CASE) on an isolated server with weights.");
  test.setTimeout(900_000);
  await page.goto("/annotation");
  await page.getByLabel("标注任务").selectOption(process.env.E2E_WHOLE_TASK!);
  const pickCase=page.getByLabel("选择病例");
  if(process.env.E2E_WHOLE_CASE)await pickCase.selectOption(process.env.E2E_WHOLE_CASE);
  const caseId=await pickCase.inputValue(), taskId=process.env.E2E_WHOLE_TASK!;
  const response=await page.request.get("/api/admin/methods",{headers:TEACHER,params:{case_id:caseId,task_id:taskId}});
  expect(response.ok(),await response.text()).toBeTruthy();
  const method=(await response.json()).methods.find((m:{method_id:string})=>m.method_id===process.env.E2E_WHOLE_METHOD);
  expect(method).toMatchObject({available:true,coverage:{scope:"volume"},prompt_requirements:[]});
  await page.getByRole("radio",{name:new RegExp(method.name)}).check();
  const start=page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/segmentation/whole-volume-runs"));
  await page.getByRole("button",{name:"一键分割整例"}).click();const submitted=await start;
  expect(submitted.ok(),await submitted.text()).toBeTruthy();
  const body=submitted.request().postDataJSON();
  expect(Object.keys(body).sort()).toEqual(["case_id","method_id","request_id","task_id"]);
  await expect(page.getByRole("heading",{name:"单框纠错"})).toBeVisible({timeout:880_000});
  const version=new URL(page.url()).searchParams.get("imaging_version")!;
  const run=await (await page.request.get("/api/admin/segmentation/runs/"+body.request_id,{headers:TEACHER})).json();
  expect(run).toMatchObject({status:"succeeded",case_id:caseId,task_id:taskId,method_id:method.method_id,coverage:{scope:"volume"}});
  expect(String(run.label_version_id)).toBe(version);
  const selected=Number(await page.getByLabel("修正类别").inputValue());
  expect(method.target_ids).toContain(selected);
  await expect(page.getByTestId("slice-canvas")).toBeVisible();
  await page.reload();await expect(page.getByLabel("修正类别")).toHaveValue(String(selected));
  await info.attach("whole-volume-receipt",{body:JSON.stringify({caseId,taskId,version,method:method.method_id,selected,coverage:run.coverage},null,2),contentType:"application/json"});
});

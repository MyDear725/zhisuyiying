import { expect, test } from "@playwright/test";
import { toClient } from "./helpers";

test("zoomed and panned review keeps its original box after 410 and ignores a late response after changing class",async({page})=>{
  const width=80,height=50;
  const empty=Buffer.alloc(width*height).toString("base64");
  const gray=Buffer.from(Array.from({length:width*height},(_,i)=>3*(i%width))).toString("base64");
  const task={task_id:"fixture_ct",name:"测试腹部",modality:"CT",plane:"axial",labels:{1:"肾",2:"脾"}};
  const run={run_id:"fake",label_version_id:3,task_id:task.task_id,case_id:"fixture",method_id:"seeded_region_growing"};
  let expire=true,previewCount=0,saveCount=0;
  let release:(()=>void)|undefined;
  const questions:{message:string;box:number[];consent_external:boolean}[]=[];
  const seen:{box:number[];mode:string;intent:string;consent_external:boolean}[]=[];
  await page.route("**/api/**",async route=>{
    const req=route.request(),path=new URL(req.url()).pathname;
    expect(req.headers()["x-demo-role"]).toBe("teacher");
    let response:unknown={};
    let status=200;
    if(path.endsWith("/imaging/tasks"))response={tasks:[task],cases:[{...run,name:"测试病例"}],runs:[run]};
    else if(path.endsWith("/imaging/frame"))response={width,height,total:7,slice_index:3,image:gray,mask:empty,initial_mask:empty,revision:0,plane:"axial",completed:false};
    else if(path.endsWith("/history"))response={history:[]};
    else if(path.endsWith("/corrections/preview")){
      const index=++previewCount;
      seen.push(req.postDataJSON());
      if(index===3)await new Promise<void>(resolve=>{release=resolve;});
      const plus=Buffer.alloc(4,1).toString("base64"),zero=Buffer.alloc(4).toString("base64");
      response={preview_id:"preview-"+index,base_revision:0,run_mode:"local",regions:[{
        region_id:"a",action:"add",status:"suggested",bbox:[15,13,17,15],add_mask:plus,remove_mask:zero,conflict_mask:zero,reason:"可见边缘支持此次修改。"
      }]};
    } else if(path.endsWith("/corrections/ask")){
      questions.push(req.postDataJSON());
      if(questions.length===3){status=502;response={detail:"视觉模型 API 返回 HTTP 503"};}
      else response={reply:"我看到的是当前框内的已保存轮廓。",model:"vision-fixture",base_revision:0,
        request_id:"api-call-"+questions.length,views:["current_slice","roi_zoom"],action:questions.length===1?"none":"widen"};
    } else if(path.endsWith("/corrections/score")){
      if(expire){status=410;response={detail:"expired"};expire=false;}
      else response={available:false,reason:"未登记参考。",mask_digest:"test-only"};
    } else if(path.endsWith("/corrections/accept"))saveCount++;
    else if(path.endsWith("/assistant/capabilities"))response={engines:[]};
    else response=[];
    await route.fulfill({status,contentType:"application/json",body:JSON.stringify(response)});
  });
  await page.setViewportSize({width:580,height:780});
  await page.goto("/annotation?tab=records&imaging_version=3");
  const action=(name:string)=>page.getByRole("button",{name,exact:true});
  const editor=page.getByRole("heading",{name:"单框纠错"});await expect(editor).toBeVisible();
  await page.getByLabel("复核方式").selectOption("vision");
  await action("拒绝外发，使用本地复核").click();
  await action("放大").click();await action("平移").click();
  const canvas=page.getByTestId("slice-canvas");await canvas.scrollIntoViewIfNeeded();
  const center=await toClient(page,28,21);
  await page.mouse.move(center.x,center.y);await page.mouse.down();await page.mouse.move(center.x+24,center.y+9,{steps:3});await page.mouse.up();
  await action("框选区域").click();await canvas.scrollIntoViewIfNeeded();
  const a=await toClient(page,10,10),b=await toClient(page,35,30);
  await page.mouse.move(a.x,a.y);await page.mouse.down();await page.mouse.move(b.x,b.y,{steps:6});await page.mouse.up();
  await expect(action("刷新当前修订并保留框")).toBeVisible();
  expect(seen[0]).toMatchObject({box:[10,10,36,31],mode:"local",consent_external:false});
  await action("刷新当前修订并保留框").click();
  const instruction=page.getByLabel("用自己的话说明意图");
  await instruction.fill("这块少了一块还是多了一块？");await action("本地解析意图").click();
  await expect(page.getByRole("status").filter({hasText:"请确认"})).toBeVisible();expect(previewCount).toBe(1);
  await instruction.fill("这块边界偏了");await action("本地解析意图").click();
  await expect(action("接受并保存本片修改")).toBeEnabled();
  expect(seen[1]).toMatchObject({intent:"reshape",box:seen[0].box,mode:"local",consent_external:false});
  await instruction.fill("解释当前区域");await action("本地解析意图").click();
  await expect(page.getByRole("status").filter({hasText:"可见边缘支持"})).toBeVisible();
  await instruction.fill("保持原样");await action("本地解析意图").click();
  await expect(page.getByRole("checkbox",{name:/区域 1/})).not.toBeChecked();
  await expect(action("接受并保存本片修改")).toBeDisabled();
  await instruction.fill("这块少了一块");await action("本地解析意图").click();
  await expect.poll(()=>previewCount).toBe(3);
  await page.getByLabel("修正类别").selectOption("2");await expect(editor).toBeVisible();
  const late=page.waitForResponse(r=>r.url().endsWith("/corrections/preview"));
  release!();await late;
  await expect(page.getByRole("heading",{name:"逐处建议"})).toHaveCount(0);
  expect(seen[2].intent).toBe("add");
  await page.getByLabel("复核方式").selectOption("vision");
  const consent=page.locator(".imaging-command").getByRole("checkbox");
  expect((await consent.boundingBox())!.width).toBeGreaterThanOrEqual(20);
  await consent.check();await canvas.scrollIntoViewIfNeeded();
  const c=await toClient(page,10,10),d=await toClient(page,35,30);
  await page.mouse.move(c.x,c.y);await page.mouse.down();await page.mouse.move(d.x,d.y,{steps:4});await page.mouse.up();
  await expect.poll(()=>previewCount).toBe(4);
  expect(seen[3]).toMatchObject({mode:"vision",consent_external:true});
  await expect(consent).not.toBeChecked();await expect(action("复用此框重新预览")).toBeDisabled();
  await consent.check();await instruction.fill("这块边界偏了");await action("本地解析意图").click();
  await expect.poll(()=>previewCount).toBe(5);
  expect(seen[4]).toMatchObject({mode:"vision",consent_external:true,label_value:2,intent:"reshape"});
  await page.getByLabel("复核方式").selectOption("local");
  await instruction.fill("这里我觉得联通处太窄了，加粗");await action("本地解析意图").click();
  await expect.poll(()=>previewCount).toBe(6);
  expect(seen[5]).toMatchObject({intent:"add",edit_goal:"widen",box:seen[4].box});
  await expect(page.getByRole("status").filter({hasText:"最靠近框中心"})).toContainText("4 个像素");
  await action("只预览这一处").click();
  await expect(page.getByRole("checkbox",{name:/区域 1/})).toBeChecked();
  await instruction.fill("这里不要加粗");await action("本地解析意图").click();
  await expect(page.getByRole("status").filter({hasText:"这句话没有执行"})).toBeVisible();
  expect(previewCount).toBe(6);
  const send=action("发送给视觉模型 API");
  await expect(send).toBeDisabled();
  const freeText="这个框里能看到什么？请先解释。";
  await instruction.fill(freeText);
  await expect(page.getByText("请先勾选上方授权，再发送给视觉模型。")).toBeVisible();
  await page.getByText("允许本次发送给视觉模型",{exact:true}).click();
  await expect(consent).toBeChecked();await expect(send).toBeEnabled();
  expect(questions).toHaveLength(0);await send.click();
  await expect(page.getByLabel("视觉模型 API 回复")).toContainText("我看到的是当前框内的已保存轮廓。");
  expect(questions[0]).toMatchObject({message:freeText,box:seen[5].box,consent_external:true});
  expect(previewCount).toBe(6);
  await instruction.fill("把这条连接稍微拓宽");await consent.check();await send.click();
  await expect.poll(()=>previewCount).toBe(7);
  expect(seen[6]).toMatchObject({intent:"add",edit_goal:"widen",mode:"local",consent_external:false});
  await expect(page.getByLabel("视觉模型 API 回复")).toContainText("vision-fixture");
  await consent.check();await send.click();await expect(page.getByText(/模型 API 调用未完成/)).toBeVisible();
  expect(previewCount).toBe(7);await expect(page.getByLabel("视觉模型 API 回复")).toHaveCount(0);
  expect(saveCount).toBe(0);
});

test("settings scopes the text assistant to historical annotations",async({page})=>{
  await page.route("**/api/admin/assistant/capabilities",route=>route.fulfill({json:{
    vision_model:"test-vision",vision_configured:true,assistants:[{id:"local",name:"历史助手",available:true,description:"文字引导"}],engines:[]}}));
  await page.goto("/assistant");
  await expect(page.getByText("服务端模型 · test-vision")).toBeVisible();
  await expect(page.getByRole("link",{name:"选择任务与病例"})).toBeVisible();
  await expect(page.getByRole("radio")).toHaveCount(0);
  await page.getByText("历史标注的文字助手与工具",{exact:true}).click();
  await expect(page.getByRole("radio",{name:/历史助手/})).toBeVisible();
});

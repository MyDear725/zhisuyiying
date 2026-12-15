import { expect, test } from "@playwright/test";

test("infant T1 boxes stay local, require consent, keep edits on failure and save only the checked proposal", async ({page})=>{
  const task={task_id:"infant",private:true,name:"合成 T1",modality:"MRI",plane:"axial",labels:{"10":"右侧额叶"}};
  const run={run_id:"test",label_version_id:7,task_id:task.task_id,case_id:"synthetic",method_id:"ours_medsam2_bijros"};
  const rows=[1,2].map(n=>({region_id:"R"+n,bbox:[21+4*n,24,23+4*n,26],action:"add",
    status:"suggested",reason:"封闭缺口",added_pixels:4,removed_pixels:0,add_mask:"AQEBAQ==",
    remove_mask:"AAAAAA==",conflict_mask:"AAAAAA=="}));
  const local={preview_id:"local",base_revision:0,run_mode:"infant_local",age_group:"06-12M",
    regions:rows, recommended_ids:["R1","R2"]};
  let previews=0,requests=0,expired=false;
  const saves:string[][]=[], boxes:number[][]=[], auth:boolean[]=[];
  await page.route("**/api/**",async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    let body:unknown=[];
    if(p.endsWith("/imaging/tasks"))body={tasks:[task],cases:[{...run,name:task.name}],runs:[run]};
    if(p.endsWith("/history"))body={history:[]};
    if(p.endsWith("/imaging/surface"))body={source:"image",meshes:[]};
    if(p.endsWith("/imaging/frame")){
      const plane=url.searchParams.get("plane");
      const [top,bottom,left,right]=(plane==="axial"?"APRL":plane==="sagittal"?"SIAP":"SIRL").split("").map(letter=>({letter,zh:letter}));
      body={plane,width:64,height:64,total:64,slice_index:Number(url.searchParams.get("slice_index")??32),
        image:Buffer.alloc(4096,100).toString("base64"),mask:Buffer.alloc(4096).toString("base64"),
        spacing:[1,1],orientation:{top,bottom,left,right},revision:0,private_case:true,infant_review:true};
    }
    if(p.endsWith("/corrections/preview")){
      previews++;
      const data=req.postDataJSON();
      expect(data).toMatchObject({mode:"local",consent_external:false,intent:"add",label_value:10});
      boxes.push(data.box);
      body=local;
    }
    if(p.endsWith("/corrections/ask")){
      requests++;
      const data=req.postDataJSON();
      auth.push(data.consent_external);
      expect(data.preview_id).toBe("local");
      expect(data.box).toEqual(boxes[0]);
      if(requests===1)return route.fulfill({status:502,json:{detail:"无效回执"}});
      body={action:"add",model:"mock",reply:"只补第二处",views:["current_slice","candidate_tiles"],base_revision:0,
        preview:{...local,preview_id:"reviewed",run_mode:"infant_vision",recommended_ids:["R2"],
          regions:rows.map((r,i)=>({...r,vision_review:{verdict:i?"select":"skip",reason:i?"邻片支持第二处":"保留第一处"}}))}};
    }
    if(p.endsWith("/corrections/score")){
      if(!expired){
        expired=true;
        return route.fulfill({status:410,json:{detail:"预览已过期"}});
      }
      body={available:false,mask_digest:"mock"};
    }
    if(p.endsWith("/corrections/accept")){
      const data=req.postDataJSON();
      expect(data.preview_id).toBe("reviewed");
      saves.push(data.accepted_region_ids);
      body={revision:1};
    }
    await route.fulfill({json:body});
  });
  await page.setViewportSize({width:1500,height:980});
  await page.goto("/annotation?tab=records&imaging_version=7&plane=axial&label=10&slice=18");
  const btn=(name:string)=>page.getByRole("button",{name,exact:true});
  await btn("框选区域").click();
  const canvas=page.getByTestId("slice-canvas");
  await canvas.scrollIntoViewIfNeeded();
  const points=await canvas.evaluate((c:HTMLCanvasElement)=>{
    const v=JSON.parse(c.dataset.view!),b=c.getBoundingClientRect();
    return [19.5,34.5].map(t=>({x:b.left+v.ox+t*v.scale,y:b.top+v.oy+t*v.scale}));
  });
  await page.mouse.move(points[0].x,points[0].y);await page.mouse.down();
  await page.mouse.move(points[1].x,points[1].y,{steps:5});await page.mouse.up();
  await btn("刷新当前修订并保留框").click();
  await btn("用当前框生成本地候选").click();
  await expect(page.getByText("本地候选 · 已勾选 2/2 处")).toBeVisible();
  expect(boxes[1]).toEqual(boxes[0]);
  const checks=page.locator(".imaging-region input");
  await checks.nth(0).uncheck();
  await btn("请视觉模型选区").click();
  await btn("取消发送").click();
  expect(requests).toBe(0);
  await btn("请视觉模型选区").click();
  await btn("仅本次同意并发送").click();
  await expect(page.getByText(/视觉复核未完成/)).toBeVisible();
  await expect(checks.first()).not.toBeChecked();
  await expect(checks.last()).toBeChecked();
  await btn("请视觉模型选区").click();
  await btn("仅本次同意并发送").click();
  await expect(page.getByText("视觉复核 · 已勾选 1/2 处")).toBeVisible();
  await expect(page.locator(".imaging-region").last()).toContainText("邻片支持第二处");
  expect(previews).toBe(2);
  expect(auth).toEqual([true,true]);
  expect(saves).toHaveLength(0);
  await btn("接受并保存本片修改").click();
  await expect.poll(()=>saves).toEqual([["R2"]]);
});

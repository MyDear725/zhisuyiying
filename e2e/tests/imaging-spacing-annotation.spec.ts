import { expect, test } from "@playwright/test";

test("thick coronal slices retain physical proportions and native edit coordinates after pan and zoom", async ({page}) => {
  // Width = 96 mm, height = 96 mm, although the raster has 96 columns and only 12 rows.
  const width = 96, height = 12;
  const data = (value:number) => Buffer.alloc(width * height, value).toString("base64");
  const task = {task_id:"geometry_ct", name:"厚层 CT", modality:"CT", plane:"coronal", labels:{"1":"目标"}};
  const run = {run_id:"demo", label_version_id:7, task_id:task.task_id, case_id:"geom", method_id:"seeded_region_growing"};
  const previews:number[][] = [];
  const brushPixels:number[][] = [];
  await page.route("**/api/**", async route => {
    const path = new URL(route.request().url()).pathname;
    let response:unknown = [];
    if (path.endsWith("/imaging/tasks")) response={tasks:[task],cases:[{...run,name:"测试 CT"}],runs:[run]};
    else if (path.endsWith("/imaging/frame")) response={width,height,total:5,slice_index:2,plane:"coronal",spacing:[8,1],
      image:data(180),mask:data(0),initial_mask:data(0),revision:0};
    else if (path.endsWith("/history")) response={history:[]};
    else if (path.endsWith("/corrections/ask")) {
      previews.push(route.request().postDataJSON().box);
      response={base_revision:0,action:"none",reply:"当前框已定位",model:"synthetic",views:["whole","roi"]};
    } else if (path.endsWith("/manual-edits")) {
      const patch=route.request().postDataJSON().manual_add;
      if (patch) {
        const [x,y,r]=patch.bbox;
        Buffer.from(patch.mask,"base64").forEach((on,i)=>{if(on)brushPixels.push([x+i%(r-x),y+Math.floor(i/(r-x))]);});
      }
      response={revision:1};
    }
    await route.fulfill({json:response});
  });
  await page.setViewportSize({width:1280,height:920});
  await page.goto("/annotation?tab=records&imaging_version=7&plane=coronal&label=1&slice=3");
  const canvas=page.getByTestId("slice-canvas");
  await expect(canvas).toBeVisible();
  await canvas.scrollIntoViewIfNeeded();
  const renderRatio=()=>canvas.evaluate((node:HTMLCanvasElement)=>{
    const ctx=node.getContext("2d")!;
    const {data:rgba}=ctx.getImageData(0,0,node.width,node.height);
    let x0=node.width,y0=node.height,x1=-1,y1=-1;
    for(let y=0;y<node.height;y++)for(let x=0;x<node.width;x++){
      if(rgba[(y*node.width+x)*4]<100)continue;
      x0=Math.min(x,x0);x1=Math.max(x,x1);y0=Math.min(y,y0);y1=Math.max(y,y1);
    }
    return x1<0?0:(x1-x0+1)/(y1-y0+1);
  });
  await expect.poll(renderRatio).toBeCloseTo(1,1);
  await page.getByRole("button",{name:"放大",exact:true}).click();
  await page.getByRole("button",{name:"平移",exact:true}).click();
  const nativeToClient=async(x:number,y:number)=>{
    await canvas.scrollIntoViewIfNeeded();
    return canvas.evaluate((node:HTMLCanvasElement,p)=>{
      const view=JSON.parse(node.dataset.view!);
      const r=node.getBoundingClientRect();
      return {x:r.x+view.ox+p.x*view.scale, y:r.y+view.oy+p.y*view.scale*8};
    },{x,y});
  };
  const center=await nativeToClient(48,6);
  await page.mouse.move(center.x,center.y);await page.mouse.down();
  await page.mouse.move(center.x+17,center.y+11,{steps:4});await page.mouse.up();
  await page.getByRole("button",{name:"框选区域",exact:true}).click();
  const a=await nativeToClient(41.4,4.25), b=await nativeToClient(54.4,7.6);
  await page.mouse.move(a.x,a.y);await page.mouse.down();
  await page.mouse.move(b.x,b.y,{steps:6});await page.mouse.up();
  await expect.poll(()=>previews[0]).toEqual([41,4,55,8]);
  await page.getByRole("button",{name:"画笔",exact:true}).click();
  const d=await nativeToClient(48.3,5.5);
  await page.mouse.click(d.x,d.y);
  await page.getByRole("button",{name:"保存本片",exact:true}).click();
  await expect.poll(()=>brushPixels.some(([x,y])=>x===48&&y===5)).toBeTruthy();
});

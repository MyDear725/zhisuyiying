import { expect, test } from "@playwright/test";

for(const plane of ["axial","sagittal"] as const) {
  test(plane+" rotation keeps markers, masks, boxes and saved brush coordinates aligned",async({page})=>{
    const task={task_id:"angles",name:"旋转测试",modality:"MRI",plane,labels:{"1":"目标"}};
    const run={run_id:"demo",label_version_id:7,task_id:task.task_id,case_id:"synthetic",method_id:"bi_jros_direct"};
    const previews:number[][]=[], painted:number[][]=[];
    const edge=(letter:string)=>({letter,zh:letter});
    await page.route("**/api/**",async route=>{
      const req=route.request(),url=new URL(req.url()),path=url.pathname;
      let response:unknown=[];
      if(path.endsWith("/imaging/tasks"))response={tasks:[task],cases:[{...run,name:task.name}],runs:[run]};
      if(path.endsWith("/history"))response={history:[]};
      if(path.endsWith("/imaging/surface"))response={source:"image",meshes:[]};
      if(path.endsWith("/imaging/frame")){
        const p=url.searchParams.get("plane");
        const [width,height,total]=p==="axial"?[80,60,40]:p==="sagittal"?[60,40,80]:[80,40,60];
        const [top,bottom,left,right]=(p==="axial"?"APRL":p==="sagittal"?"SIAP":"SIRL").split("").map(edge);
        const image=Buffer.alloc(width*height,80),mask=Buffer.alloc(width*height),bits=Buffer.alloc(width*height/8);
        for(let y=0;y<height/2;y++)for(let x=0;x<width/2;x++){
          const i=y*width+x;
          image[i]=210;
          if(y>=height/8 && y<3*height/8 && x>=width/8 && x<3*width/8){
            mask[i]=1;bits[i>>3]|=1<<(i&7);
          }
        }
        response={plane:p,width,height,total,slice_index:Number(url.searchParams.get("slice_index")??total/2),
          spacing:p==="axial"?[1,1]:[2,1],orientation:{top,bottom,left,right},revision:0,
          image:image.toString("base64"),mask:mask.toString("base64"),label_layers:{1:bits.toString("base64")}};
      }
      if(path.endsWith("/corrections/ask")){
        previews.push(req.postDataJSON().box);
        response={base_revision:0,action:"none",reply:"已定位",model:"synthetic",views:["whole","roi"]};
      }
      if(path.endsWith("/manual-edits")){
        const patch=req.postDataJSON().manual_add;
        const [x,y,r]=patch.bbox;
        Buffer.from(patch.mask,"base64").forEach((v,i)=>{if(v)painted.push([x+i%(r-x),y+Math.floor(i/(r-x))]);});
        response={revision:1};
      }
      await route.fulfill({json:response});
    });
    await page.setViewportSize({width:1500,height:980});
    await page.goto("/annotation?tab=records&imaging_version=7&plane="+plane+"&label=1&slice=18");
    for(const [p,edges] of [["axial","PALR"],["sagittal","PASI"],["coronal","SIRL"]]){
      const cell=page.locator('.volume-cell[data-plane="'+p+'"]');
      await expect(cell.locator(".ori")).toHaveText(edges.split(""));
      // The native upper-left marker must be bottom-right, bottom-left or upper-left respectively.
      const samples=await cell.locator("canvas").evaluate((c:HTMLCanvasElement,plane)=>{
        const v=JSON.parse(c.dataset.view!);
        const width=80*v.scale,height=(plane==="coronal"?80:60)*v.scale;
        const read=(x:number,y:number)=>Array.from(c.getContext("2d")!.getImageData(
          Math.floor(v.ox+x*width),Math.floor(v.oy+y*height),1,1).data.slice(0,3));
        return [read(plane==="axial" ? .75 : .25,plane==="coronal" ? .25 : .75),
          read(plane==="axial" ? .94 : .06,plane==="coronal" ? .06 : .94),read(.75,.25)];
      },p);
      expect(samples[0][2]).toBeGreaterThan(samples[0][0]+60);
      expect(samples[1]).toEqual([210,210,210]);
      expect(samples[2]).toEqual([80,80,80]);
    }
    const canvas=page.getByTestId("slice-canvas");
    await page.getByRole("button",{name:"放大",exact:true}).click();
    await page.getByRole("button",{name:"框选区域",exact:true}).click();
    await canvas.scrollIntoViewIfNeeded();
    const at=async(x:number,y:number)=>canvas.evaluate((c:HTMLCanvasElement,[x,y])=>{
      const v=JSON.parse(c.dataset.view!),b=c.getBoundingClientRect();
      return {x:b.left+v.ox+x*v.scale,y:b.top+v.oy+y*v.scale};
    },[x,y]);
    const a=await at(25.5,16.5),b=await at(43.5,36.5);
    await page.mouse.move(a.x,a.y);await page.mouse.down();
    await page.mouse.move(b.x,b.y,{steps:4});await page.mouse.up();
    await expect.poll(()=>previews[0]).toEqual(plane==="axial"?[36,23,55,44]:[23,12,44,22]);
    await page.getByRole("button",{name:"画笔",exact:true}).click();
    await canvas.scrollIntoViewIfNeeded();
    const d=await at(58.5,21.5);
    await page.mouse.click(d.x,d.y);
    await page.getByRole("button",{name:"保存本片",exact:true}).click();
    await expect.poll(()=>painted).toContainEqual(plane==="axial"?[21,38]:[38,29]);
  });
}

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

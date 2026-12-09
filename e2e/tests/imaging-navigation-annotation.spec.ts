import { expect, test } from "@playwright/test";

test("wheel navigation keeps the current pixels and camera until the latest slice is ready", async ({ page }) => {
  const task = { task_id:"nav", name:"阅片测试", modality:"MRI", plane:"coronal", labels:{"1":"目标一","2":"目标二"} };
  const run = { run_id:"nav", task_id:task.task_id, case_id:"synthetic", label_version_id:7, method_id:"bi_jros_direct" };
  const requests:number[] = [];
  const writes:string[] = [];
  let release!:()=>void;
  const hold = new Promise<void>(resolve=>{release=resolve;});
  let releaseAxial!:()=>void, axialRequested=false;
  const axialHold=new Promise<void>(resolve=>{releaseAxial=resolve;});
  await page.route("**/api/**", async route=>{
    const req=route.request(), url=new URL(req.url());
    const path=url.pathname;
    if(req.method()!=="GET") writes.push(path);
    let response:unknown=[];
    if(path.endsWith("/imaging/tasks")) response={tasks:[task],cases:[{...run,name:"阅片测试"}],runs:[run]};
    else if(path.endsWith("/history")) response={history:[]};
    else if(path.endsWith("/imaging/frame")) {
      const plane=url.searchParams.get("plane")!;
      const total=plane==="sagittal"?160:plane==="axial"?224:192;
      const slice=Number(url.searchParams.get("slice_index") ?? Math.floor(total/2));
      if(plane==="coronal" && !url.searchParams.has("display_only")) {
        requests.push(slice);
        if(slice===97) await hold;
      }
      if(plane==="axial" && slice===114) { axialRequested=true; await axialHold; }
      const width=plane==="sagittal"?192:160, height=plane==="axial"?192:224;
      const raster=(value:number)=>Buffer.alloc(width*height,value).toString("base64");
      response={width,height,total,plane,slice_index:slice,spacing:[1,1],revision:1,
        image:raster(slice+20),mask:raster(0),initial_mask:raster(0),label_layers:{}};
    }
    await route.fulfill({json:response}).catch(()=>{}); // A superseded slice request can already be aborted.
  });
  await page.setViewportSize({width:1440,height:900});
  await page.goto("/annotation?tab=records&imaging_version=7&plane=coronal&slice=97&label=1");
  const main=page.locator(".volume-active canvas");
  const counter=page.locator(".image-stage-top");
  const centerPixel=()=>main.evaluate((c:HTMLCanvasElement)=>
    c.getContext("2d")!.getImageData(c.width>>1,c.height>>1,1,1).data[0]);
  await expect.poll(centerPixel).toBe(116);
  await expect(page.locator(".volume-pane canvas[data-view]")).toHaveCount(2);
  await page.getByRole("button",{name:"放大",exact:true}).click();
  await main.hover();
  const original=await main.elementHandle();
  const camera=await main.getAttribute("data-view");
  const sideHeader=(p:string)=>page.locator(".volume-pane[data-plane="+p+"] header");
  await expect(sideHeader("axial")).toContainText("113 / 224");
  await expect(sideHeader("sagittal")).toContainText("81 / 160");
  await page.mouse.wheel(0,100);
  try {
    await expect.poll(()=>requests.includes(97)).toBeTruthy();
    await expect(counter).toContainText("97 /");
    await expect(sideHeader("axial")).toContainText("113 / 224");
    expect(await centerPixel()).toBe(116);
    expect(await original!.evaluate(c=>c.isConnected)).toBeTruthy();
    await expect(page.locator("#annotation-tools")).toHaveJSProperty("inert",true);
    await page.mouse.wheel(0,100);
    await expect.poll(()=>axialRequested).toBeTruthy();
    await expect(counter).toContainText("97 /");
    await expect(sideHeader("sagittal")).toContainText("81 / 160");
    releaseAxial();
    await expect(counter).toContainText("99 /");
    await expect.poll(centerPixel).toBe(118);
    await expect(sideHeader("sagittal")).toContainText("83 / 160");
    await expect(sideHeader("axial")).toContainText("115 / 224");
    // This fixture has only grey image pixels. None of the three linked canvases should paint a coloured locator.
    const hasLocator=await page.locator(".volume-viewer canvas").evaluateAll(nodes=>nodes.some(node=>{
      const canvas=node as HTMLCanvasElement;
      const pixels=canvas.getContext("2d")!.getImageData(0,0,canvas.width,canvas.height).data;
      for(let i=0;i<pixels.length;i+=4)if(pixels[i+1]-pixels[i]>20 && pixels[i+2]-pixels[i]>20)return true;
      return false;
    }));
    expect(hasLocator).toBe(false);
  } finally {release();releaseAxial();}
  expect(await main.getAttribute("data-view")).toBe(camera);
  await page.getByLabel("修正类别").selectOption("all");
  await expect(page.getByRole("heading",{name:"全部标签"})).toBeVisible();
  await page.getByLabel("修正类别").selectOption("2");
  await expect(page.locator("#annotation-tools")).toHaveJSProperty("inert",false);
  expect(await original!.evaluate(c=>c.isConnected)).toBeTruthy();
  expect(await main.getAttribute("data-view")).toBe(camera);
  await page.getByRole("button",{name:"1:1",exact:true}).click();
  await expect.poll(()=>main.evaluate(c=>JSON.parse(c.getAttribute("data-view")!).scale)).toBe(1);
  await page.getByRole("button",{name:"切换到矢状位"}).click();
  await expect(counter).toContainText("矢状位");
  const side=page.locator(".volume-pane[data-plane=coronal]");
  await expect(side.locator("header")).toContainText("99 /");
  await side.locator("canvas").hover();
  await page.mouse.wheel(0,-100);
  await expect(side.locator("header")).toContainText("98 /");
  await expect(counter).toContainText("82 / 160");
  await expect(sideHeader("axial")).toContainText("114 / 224");
  expect(writes).toEqual([]);
});

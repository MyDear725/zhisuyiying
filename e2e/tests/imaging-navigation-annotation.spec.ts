import { expect, test } from "@playwright/test";

test("an outdated records list reloads the current build once before editing",async({page})=>{
  let documents=0, checks=0;
  await page.route("**/api/**",route=>route.fulfill({json:route.request().url().endsWith("/imaging/tasks")
    ? {tasks:[],cases:[],runs:[]} : []}));
  await page.route("**/annotation?tab=records",async route=>{
    documents++;
    await route.continue();
  });
  await page.route("**/index.html",async route=>{
    checks++;
    if(checks===1)await route.fulfill({contentType:"text/html",body:'<script type="module" src="/assets/new-build.js"></script>'});
    else await route.continue();
  });
  await page.goto("/annotation?tab=records",{waitUntil:"domcontentloaded"});
  await expect.poll(()=>documents).toBe(2);
  await expect(page.locator(".imaging-records")).toBeVisible();
  await expect.poll(()=>checks).toBe(2);
  expect(documents).toBe(2);
});

test("label transparency changes only the three slice overlays and persists across reloads", async ({page})=>{
  const task={task_id:"alpha",name:"叠加测试",modality:"MRI",plane:"coronal",labels:{"1":"目标一","2":"目标二"}};
  const run={run_id:"alpha",task_id:task.task_id,case_id:"synthetic",label_version_id:7,method_id:"bi_jros_direct"};
  const mask=Buffer.alloc(64*64), bits=Buffer.alloc(mask.length/8);
  for(let y=20;y<44;y++) for(let x=20;x<44;x++){
    const i=y*64+x;
    mask[i]=1;
    bits[i>>3]|=1<<(i&7);
  }
  let reads=0;
  const writes:string[]=[];
  await page.route("**/api/**",async route=>{
    const req=route.request(), url=new URL(req.url());
    if(req.method()!=="GET") writes.push(url.pathname);
    let response:unknown=[];
    if(url.pathname.endsWith("/imaging/tasks")) response={tasks:[task],cases:[{...run,name:task.name}],runs:[run]};
    if(url.pathname.endsWith("/assistant/capabilities")) response={assistants:[],engines:[]};
    if(url.pathname.endsWith("/history")) response={history:[]};
    if(url.pathname.endsWith("/imaging/surface")) response={source:"image",meshes:[]};
    if(url.pathname.endsWith("/imaging/frame")){
      reads++;
      response={width:64,height:64,total:64,plane:url.searchParams.get("plane"),slice_index:32,spacing:[1,1],revision:1,
        image:Buffer.alloc(mask.length,100).toString("base64"),mask:mask.toString("base64"),label_layers:{1:bits.toString("base64")}};
    }
    await route.fulfill({json:response});
  });
  await page.addInitScript(()=>localStorage.setItem("zsyy.imaging.buttonTransparency","95"));
  const entry=await page.goto("/annotation?tab=records");
  expect(entry?.headers()["cache-control"]).toContain("no-store");
  await page.locator(".imaging-records .record-card").filter({hasText:"叠加测试"}).click();
  const slider=page.getByRole("slider",{name:"标注透明度"});
  await expect(slider).toHaveValue("50");
  const canvases=page.locator(".volume-quad canvas[data-view]");
  await expect(canvases).toHaveCount(3);
  const colors=()=>canvases.evaluateAll(nodes=>nodes.map(node=>{
    const c=node as HTMLCanvasElement;
    return Array.from(c.getContext("2d")!.getImageData(c.width>>1,c.height>>1,1,1).data.slice(0,3));
  }));
  const buttonStyles=()=>page.locator("#annotation-tools .btn[aria-pressed]").evaluateAll(nodes=>nodes.map(n=>{
    const s=getComputedStyle(n);
    return [s.background,s.color,s.opacity];
  }));
  const original=await buttonStyles(), initialReads=reads;
  expect(original.length).toBeGreaterThan(0);
  await expect.poll(async()=> (await colors()).every(([r,g,b])=>r<g && g<b && b<255)).toBe(true);
  await slider.fill("0");
  await expect.poll(colors).toEqual(Array(3).fill([0,153,255]));
  await slider.fill("100");
  await expect.poll(colors).toEqual(Array(3).fill([100,100,100]));
  expect(await buttonStyles()).toEqual(original);
  await page.getByLabel("修正类别").selectOption("all");
  await expect.poll(colors).toEqual(Array(3).fill([100,100,100]));
  await slider.fill("0");
  await expect.poll(colors).toEqual(Array(3).fill([74,208,185]));
  expect(reads).toBe(initialReads);
  await slider.fill("73");
  await page.reload();
  await expect(slider).toHaveValue("73");
  expect(writes).toEqual([]);
});

test("wheel navigation keeps the current pixels and camera until the latest slice is ready", async ({ page }) => {
  const task = { task_id:"nav", name:"阅片测试", modality:"MRI", plane:"coronal", labels:{"1":"目标一","2":"目标二"} };
  const run = { run_id:"nav", task_id:task.task_id, case_id:"synthetic", label_version_id:7, method_id:"bi_jros_direct" };
  const requests:number[] = [];
  const surfaces:string[] = [];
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
    else if(path.endsWith("/imaging/surface")) {
      surfaces.push(url.search);
      response={source:"image",level:25,meshes:[{label:0,
        vertices:Buffer.from(new Float32Array([0,0,0, 10,0,0, 0,10,0]).buffer).toString("base64"),
        faces:Buffer.from(new Uint32Array([0,1,2]).buffer).toString("base64")}]};
    }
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
  const grid=page.locator(".volume-quad");
  const cells=grid.locator(".volume-cell");
  await expect(cells).toHaveCount(4);
  await expect(grid.getByTestId("sample-surface-canvas")).toBeVisible();
  const before=await grid.boundingBox();
  const positions=await cells.evaluateAll(nodes=>nodes.map(n=>{
    const {x,y,width,height}=n.getBoundingClientRect();
    return {x,y,width,height};
  }));
  const [edit,upper,lower,overview]=positions;
  expect(edit.x).toBe(overview.x);
  expect(upper.x).toBe(lower.x);
  expect(edit.y).toBe(upper.y);
  expect(overview.y).toBe(lower.y);
  expect(upper.x).toBeGreaterThan(edit.x);
  expect(overview.y).toBeGreaterThan(edit.y);
  for (let i=0;i<4;i++) {
    const cell=cells.nth(i);
    const toggle=cell.locator(".volume-expand");
    const originalCanvas=await cell.locator("canvas").elementHandle();
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded","true");
    await expect(grid.locator(".volume-cell:visible")).toHaveCount(1);
    const area=await cell.boundingBox();
    expect(area!.width).toBeGreaterThan(before!.width * .95);
    expect(area!.height).toBeGreaterThan(before!.height * .95);
    expect(await grid.boundingBox()).toEqual(before);
    if(i%2) await page.keyboard.press("Escape");
    else await toggle.click();
    await expect(grid.locator(".volume-cell:visible")).toHaveCount(4);
    expect(await originalCanvas!.evaluate(c=>c.isConnected)).toBeTruthy();
  }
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
    const hasLocator=await grid.locator("canvas[data-view]").evaluateAll(nodes=>nodes.some(node=>{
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
  expect(surfaces).toHaveLength(1);
  expect(writes).toEqual([]);
});

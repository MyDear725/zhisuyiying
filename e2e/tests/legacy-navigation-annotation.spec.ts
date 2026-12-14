import { expect, test } from "@playwright/test";

test("practice keeps the three slices linked and saves a stroke under its original slice", async ({page}) => {
  const shape = {sagittal:24, coronal:34, axial:40};
  const size = {
    sagittal:[shape.coronal,shape.axial], coronal:[shape.sagittal,shape.axial], axial:[shape.sagittal,shape.coronal],
  };
  const exercise = {
    id:8, title:"三视图练习", mode:"practice", target_name:"测试标签", case_id:"synthetic",
    plane:"sagittal", plane_zh:"矢状位", target_slices:[9,12], n_slices:shape.sagittal,
    width:shape.coronal, height:shape.axial, spacing_mm:[1,1], hints_allowed:false,
  };
  const requested:number[] = [];
  const savedMasks:{slice_index:number;mask:string}[] = [];
  let releaseSave!:()=>void;
  const holdSave = new Promise<void>(resolve=>{releaseSave=resolve;});
  await page.route("**/api/**",async route=>{
    const req=route.request(), url=new URL(req.url()), path=url.pathname;
    let response:unknown;
    if(path==="/api/exercises/8") response=exercise;
    else if(path.endsWith("/attempts") && req.method()==="POST") {
      response={id:5,attempt_no:1,status:"in_progress",answer_label_version_id:2,hints:[],masks:[]};
    } else if(path.endsWith("/frames")) {
      const p=url.searchParams.get("plane") as keyof typeof shape;
      const index=Number(url.searchParams.get("slice_index")??Math.floor(shape[p]/2));
      const [width,height]=size[p];
      response={case_id:"synthetic",plane:p,slice_index:index,total:shape[p],width,height,spacing:[1,1],
        gray:Buffer.alloc(width*height,100+index).toString("base64")};
    } else if(path.includes("/slices/")) {
      const index=Number(path.split("/").pop());
      requested.push(index);
      response={...exercise,slice_index:index,spacing_mm:[1,1],p_low:0,p_high:255,vmin:0,vmax:255,
        data:Array(exercise.width*exercise.height).fill(index+100)};
    } else if(path==="/api/attempts/5/draft" && req.method()==="PUT") {
      savedMasks.push(...req.postDataJSON().masks);
      await holdSave;
      response={saved_at:"2026-01-01T12:00:00Z"};
    } else {
      throw new Error("Unexpected mock API request "+req.method()+" "+path);
    }
    await route.fulfill({json:response}).catch(()=>{});
  });

  await page.goto("/practice/8");
  const main=page.locator(".volume-active canvas");
  const side=(p:string)=>page.locator(".volume-pane[data-plane="+p+"]");
  const axial=side("axial").getByRole("slider");
  const coronal=side("coronal").getByRole("slider");
  const primary=page.getByRole("slider",{name:"切片位置",exact:true});
  await expect(main).toHaveAttribute("data-view",/.+/);
  await expect(axial).toBeEnabled();
  await expect(coronal).toBeEnabled();
  const initialAxial=Number(await axial.inputValue());
  const initialCoronal=Number(await coronal.inputValue());

  await side("coronal").locator("canvas").hover();
  await page.mouse.wheel(0,100);
  await expect(primary).toHaveValue("10");
  await expect(coronal).toHaveValue(String(initialCoronal+1));
  await expect(axial).toHaveValue(String(initialAxial+1));
  expect(requested.filter(i=>i===10)).toHaveLength(1);

  await page.getByTestId("target-12").click();
  await expect(coronal).toHaveValue(String(initialCoronal+3));
  await expect(axial).toHaveValue(String(initialAxial+3));
  await expect.poll(()=>main.evaluate((c:HTMLCanvasElement)=>c.getContext("2d")!.getImageData(c.width>>2,c.height>>1,1,1).data[0])).toBe(112);
  await main.click();
  await expect(page.getByTestId("target-12")).toContainText("已画");
  await main.hover();
  await page.mouse.wheel(0,100);
  await expect(primary).toHaveValue("13");
  await expect(axial).toHaveValue(String(initialAxial+4));
  try {
    await expect.poll(()=>savedMasks.length).toBe(1);
    expect(savedMasks[0].slice_index).toBe(12);
    expect(Buffer.from(savedMasks[0].mask,"base64").some(v=>v!==0)).toBeTruthy();
    await expect(coronal).toBeDisabled();
    await side("coronal").locator("canvas").hover();
    await page.mouse.wheel(0,100);
    await expect(primary).toHaveValue("13");
  } finally { releaseSave(); }
  await expect(coronal).toBeEnabled();
  await coronal.focus();
  await page.keyboard.press("ArrowRight");
  await expect(primary).toHaveValue("14");
  await expect(axial).toHaveValue(String(initialAxial+5));
});

test("legacy correction protects edits and restores all positions after a failed slice read", async ({page})=>{
  const pixels=32*32, zero=Buffer.alloc(pixels).toString("base64");
  const region=Buffer.alloc(pixels);
  for(let y=4;y<12;y++)region.fill(1,y*32+4,y*32+12);
  const labels=region.toString("base64");
  const item={id:"synthetic",dataset_id:"legacy",plane:"sagittal",initial_slice:9,n_slices:32,shape:[32,32,32]};
  const run={id:"legacy",case_id:item.id,method:"bi_jros",label_version_id:3,label_values:[1,2]};
  let failSlice=false;
  const writes:string[]=[];
  await page.route("**/api/**",async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname;
    let json:unknown=[],status=200;
    if(path.endsWith("/assistant/cases"))json=[item];
    else if(path.endsWith("/assistant/capabilities"))json={engines:[],assistants:[]};
    else if(path.endsWith("/workflow/runs"))json=[run];
    else if(path.endsWith("/coverage"))json={saved_slices:[]};
    else if(path.endsWith("/imaging/tasks"))json={runs:[],tasks:[],cases:[]};
    else if(path.endsWith("/frames")){
      const i=Number(url.searchParams.get("slice_index")??16);
      json={case_id:item.id,slice_index:i,gray:Buffer.alloc(pixels,100+i).toString("base64"),width:32,height:32,total:32,spacing:[1,1],labels};
    } else if(path.endsWith("/preview-dice"))json={available:false,reason:"合成病例不含参考标签"};
    else if(path.includes("/classes/slices/"))json={labels,width:32,height:32,revision:1};
    else if(path.includes("/slices/")){
      const i=Number(path.split("/").pop());
      if(failSlice && i===12){status=503;json={detail:"模拟读取失败"};}
      else json={case_id:item.id,plane:item.plane,slice_index:i,width:32,height:32,p_low:0,p_high:255,vmin:0,vmax:255,
        data:Array(pixels).fill(100+i),spacing_mm:[1,1],mask:zero};
    }
    if(request.method()!=="GET" && !path.endsWith("/preview-dice"))writes.push(request.method()+" "+path);
    await route.fulfill({status,json}).catch(()=>{});
  });

  await page.goto("/annotation?tab=records");
  await page.locator(".record-card").filter({hasText:"bi_jros"}).click();
  const main=page.locator(".volume-active canvas");
  const blueViews=()=>page.locator(".volume-viewer canvas[data-view]").evaluateAll(nodes=>nodes.filter(node=>{
    const c=node as HTMLCanvasElement;
    const pixels=c.getContext("2d")!.getImageData(0,0,c.width,c.height).data;
    for(let i=0;i<pixels.length;i+=4) if(pixels[i+2]-pixels[i]>60) return true;
    return false;
  }).length);
  await expect.poll(blueViews).toBe(3);
  await page.getByLabel("标注透明度").fill("100");
  await expect.poll(blueViews).toBe(0);
  await page.getByLabel("标注透明度").fill("50");
  const pane=page.locator(".volume-pane[data-plane=axial]");
  const axial=pane.getByRole("slider");
  const coronal=page.locator(".volume-pane[data-plane=coronal]").getByRole("slider");
  await expect(axial).toBeEnabled();
  await pane.locator("canvas").hover();
  await page.mouse.wheel(0,100);
  await expect(page.locator(".image-stage-top")).toContainText("第 11 / 32 片");
  await expect(axial).toBeEnabled();
  await main.click();
  await expect(axial).toBeDisabled();
  await page.getByRole("button",{name:"丢弃本片修改",exact:true}).click();
  await page.getByRole("button",{name:"少画了一块",exact:true}).click();
  await expect(page.getByRole("heading",{name:"局部纠错 · 标签 1"})).toBeVisible();
  await expect.poll(blueViews).toBe(3);
  await expect(axial).toBeEnabled();
  await main.hover();
  await page.mouse.wheel(0,100);
  const header=page.locator("section.panel > header");
  await expect(header).toContainText("第 12 / 32 片");
  const previousAxial=await axial.inputValue(),previousCoronal=await coronal.inputValue();
  await main.click();
  await expect(axial).toBeDisabled();
  await page.getByRole("button",{name:"丢弃预览",exact:true}).click();
  await expect(axial).toBeEnabled();

  failSlice=true;
  await pane.locator("canvas").hover();
  await page.mouse.wheel(0,100);
  await expect(page.getByText("模拟读取失败",{exact:true})).toBeVisible();
  await expect(axial).toHaveValue(previousAxial);
  await expect(coronal).toHaveValue(previousCoronal);
  await expect(header).toContainText("第 12 / 32 片");
  expect(writes).toEqual([]);
});

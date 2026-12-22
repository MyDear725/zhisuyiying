import { expect, test } from "@playwright/test";

test("原片预览四个黑底画布一屏显示，移除各自工具条后仍能联动、缩放和复位",async({page})=>{
  await page.setViewportSize({width:1366,height:768});
  const task={task_id:"preview",name:"预览测试",modality:"MRI",plane:"coronal",labels:{1:"目标"}};
  const item={task_id:task.task_id,case_id:"sample",name:"模拟样本"};
  const writes:string[]=[];
  await page.route("**/api/**",route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname;
    if(req.method()!=="GET")writes.push(path);
    let json:unknown=[];
    if(path.endsWith("/imaging/tasks"))json={tasks:[task],cases:[item],runs:[]};
    if(path.endsWith("/methods"))json={methods:[]};
    if(path.endsWith("/imaging/surface"))json={source:"image",level:25,meshes:[{label:0,
      vertices:Buffer.from(new Float32Array([0,0,0,10,0,0,0,10,0]).buffer).toString("base64"),
      faces:Buffer.from(new Uint32Array([0,1,2]).buffer).toString("base64")}]};
    if(path.endsWith("/imaging/frame"))json={plane:url.searchParams.get("plane"),width:32,height:32,total:32,
      revision:0,slice_index:Number(url.searchParams.get("slice_index")??16),spacing:[1,1],
      image:Buffer.alloc(32*32,120).toString("base64")};
    return route.fulfill({json});
  });
  const user={user_id:"admin",display_name:"测试管理员",role:"student",is_admin:true};
  await page.route("**/api/collab/v1/auth/login",route=>route.fulfill({json:{user,access_token:"preview-only"}}));
  await page.route("**/api/collab/v1/me",route=>route.fulfill({json:user,headers:{"X-Platform":"integrated"}}));
  await page.goto("/annotation");
  await page.getByRole("button",{name:"管理员",exact:true}).click();
  await page.getByLabel("账号",{exact:true}).fill("admin");
  await page.getByLabel("密码",{exact:true}).fill("preview-only");
  await page.getByRole("button",{name:"登录",exact:true}).click();
  const grid=page.locator(".imaging-preview .volume-quad");
  await expect(grid.locator("canvas")).toHaveCount(4);
  await expect(grid.locator("footer:visible, .surface-controls:visible, input[type=range]:visible")).toHaveCount(0);
  const area=(await grid.boundingBox())!;
  expect(area.y+area.height).toBeLessThanOrEqual(768);
  const positions=()=>grid.locator(".volume-cell").evaluateAll(nodes=>Object.fromEntries(nodes.map(node=>{
    const {x,y}=node.getBoundingClientRect();
    return [node.getAttribute("data-plane")??"surface",{x,y}];
  })));
  const before=await positions();
  expect(before.axial.x).toBe(before.surface.x);
  expect(before.axial.y).toBe(before.sagittal.y);
  expect(before.sagittal.x).toBe(before.coronal.x);
  expect(before.surface.y).toBe(before.coronal.y);
  await expect.poll(()=>grid.locator("canvas").evaluateAll(nodes=>nodes.every(node=>{
    const canvas=node as HTMLCanvasElement;
    return canvas.getContext("2d")!.getImageData(1,1,1,1).data.slice(0,3).every(channel=>channel===0);
  }))).toBe(true);
  const active=grid.locator(".volume-active canvas");
  await active.hover();
  await page.mouse.wheel(0,100);
  await expect(grid.locator("[data-plane] header")).toHaveText([/18 \/ 32/,/18 \/ 32/,/18 \/ 32/]);
  const scale=async()=>JSON.parse((await active.getAttribute("data-view"))!).scale;
  const original=await scale();
  await page.keyboard.down("Control");await page.mouse.wheel(0,-160);await page.keyboard.up("Control");
  await expect.poll(scale).toBeGreaterThan(original);
  await active.dblclick();
  await expect.poll(scale).toBeCloseTo(original);
  await grid.getByRole("button",{name:"切换到矢状位"}).click();
  await expect(grid.locator(".volume-active")).toHaveAttribute("data-plane","sagittal");
  expect(await positions()).toEqual(before);
  await grid.getByRole("button",{name:"展开矢状位视图"}).click();
  await expect(grid.locator("canvas:visible")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(grid.locator("canvas:visible")).toHaveCount(4);
  const jump=page.getByLabel("切片编号");
  await jump.fill("22");
  await jump.press("Enter");
  await expect(grid.locator(".volume-active header")).toContainText("22 / 32");
  await page.getByRole("button",{name:"上一片"}).click();
  await expect(jump).toHaveValue("21");
  await page.getByRole("button",{name:"切片缩略图"}).click();
  await expect(page.getByRole("button",{name:"查看第 21 张切片"})).toHaveAttribute("aria-pressed","true");
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  expect(writes).toEqual([]);
});

import { test as base, expect, type Page } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import path from "node:path";

const test = base.extend<{ isolated: void }>({
  isolated: [async ({}, use) => {
    const server = spawn(process.env.PYTHON || (process.platform === "win32" ? "python" : "python3"),
      ["-B", "mock_server.py", "18091"], { cwd: path.join(__dirname, "../../contracts/collab/v1"), windowsHide: true });
    try {
      await Promise.race([once(server.stdout,"data"), once(server,"exit").then(()=>{throw Error("Cannot start isolated mock")})]);
      await use();
    } finally {
      if (server.exitCode == null) { const stopped=once(server,"exit"); server.kill(); await stopped; }
    }
  }, {auto:true}],
});
const button = (p:Page,name:string) => p.getByRole("button",{name,exact:true});
const identities = {admin:"管理员",student:"初学者",reviewer:"研究生",doctor:"终审医生"};
async function login(p:Page,user:keyof typeof identities) {
  await p.goto("/collab");
  await button(p,identities[user]).click();
  await expect(p.getByRole("heading",{name:identities[user]+"登录"})).toBeVisible();
  await p.getByLabel("账号",{exact:true}).fill(user);
  await p.getByLabel("密码",{exact:true}).fill("demo-only");
  await button(p,"登录").click();
  await expect(button(p,"退出登录")).toBeVisible();
}
test("选择风景卡只进入登录，支持返回、切换身份和拒绝不匹配的账号",async({page:p})=>{
  let requests=0;
  p.on("request",r=>{if(r.url().endsWith("/auth/login"))requests++;});
  await p.goto("/collab");
  await expect(p.getByRole("heading",{name:"选择你的身份"})).toBeVisible();
  await expect(p.getByLabel("密码",{exact:true})).toHaveCount(0);
  for(const title of Object.values(identities)) {
    const card=button(p,title);
    await expect(card).toBeVisible();
    await expect.poll(()=>card.locator("img").evaluate((img:HTMLImageElement)=>img.naturalWidth)).toBeGreaterThan(0);
  }
  const first=button(p,"管理员");
  await first.hover();
  await expect(first.locator("small")).toHaveCSS("opacity","1");
  await first.click();
  await expect(p.getByRole("heading",{name:"管理员登录"})).toBeVisible();
  await expect(p.getByLabel("账号",{exact:true})).toHaveValue("admin");
  await p.goBack();
  await button(p,"初学者").focus();
  await p.keyboard.press("Enter");
  await expect(p.getByRole("heading",{name:"初学者登录"})).toBeVisible();
  await button(p,"重新选择身份").click();
  await button(p,"终审医生").click();
  expect(requests).toBe(0);
  await p.getByLabel("账号",{exact:true}).fill("student");
  await button(p,"登录").click();
  await expect(p.getByRole("alert")).toContainText("身份不符");
  await expect(button(p,"退出登录")).toHaveCount(0);
  await button(p,"重新选择身份").click();
  await button(p,"研究生").click();
  await button(p,"登录").click();
  await expect(p.getByRole("heading",{name:"复核收件箱"})).toBeVisible();
  await button(p,"退出登录").click();
  await expect(p.getByRole("heading",{name:"选择你的身份"})).toBeVisible();
});
async function assign(p:Page) {
  await login(p,"admin");
  await p.getByLabel("项目名称").fill("脑影像学习组");
  await p.getByLabel("初学者",{exact:true}).selectOption("student");
  await button(p,"创建项目").click();
  await expect(p.getByText("模拟样本 001",{exact:true})).toBeVisible();
  await button(p,"确认派单").click();
  await expect(p.getByRole("status").filter({hasText:"已分配"})).toBeVisible();
  await button(p,"退出登录").click();
}
async function start(p:Page,method:string) {
  await login(p,"student");
  await p.getByRole("link",{name:"开始标注"}).click();
  await button(p,method).click();
  await expect(p.getByTestId("slice-canvas")).toBeVisible();
}
async function drag(p:Page) {
  const rect = (await p.getByTestId("slice-canvas").boundingBox())!;
  await p.mouse.move(rect.x+rect.width*.43,rect.y+rect.height*.4);
  await p.mouse.down();
  await p.mouse.move(rect.x+rect.width*.59,rect.y+rect.height*.58,{steps:10});
  await p.mouse.up();
}
test("派单到研究生接件，提交稿锁定，疑问定位和已保存笔迹跨账号一致", async ({page:p})=>{
  const legacy:string[]=[];
  p.on("request",r=>{ if(r.url().includes("/api/admin/")||r.headers()["x-demo-role"])legacy.push(r.url()); });
  await assign(p);
  await start(p,"手动勾画");
  await button(p,"切换到冠状位").click();
  await expect(p.locator(".volume-active[data-plane=coronal]")).toBeVisible();
  await button(p,"上一片").click();
  await expect(p.getByLabel("切片编号")).toHaveValue("8");
  await drag(p);
  await button(p,"保存本片").click();
  await expect(p.getByText("已保存 r1",{exact:true})).toBeVisible();
  await p.getByRole("link",{name:"返回任务"}).click();
  await p.getByRole("link",{name:"继续标注"}).click();
  await expect(p.locator(".volume-active[data-plane=coronal]")).toBeVisible();
  await expect(p.getByLabel("切片编号")).toHaveValue("8");
  await button(p,"框选提问").click();await drag(p);
  await p.getByLabel("疑问内容").fill("这个边界应该保留吗？");
  const post=p.waitForRequest(r=>r.url().endsWith("/notes")&&r.method()==="POST");
  await button(p,"记录疑问").click();
  const note=(await post).postDataJSON();
  expect(note.location).toMatchObject({plane:"coronal",slice_index:7,label_value:1});
  expect(note.expected_revision).toBe(1);
  await expect(p.getByText("这个边界应该保留吗？",{exact:true})).toBeVisible();
  await button(p,"提交复核").click();
  const sent:string[]=[];
  p.on("request",r=>{if(r.url().endsWith("/transitions"))sent.push(r.url());});
  await button(p,"确认提交").dblclick();
  await expect(p.getByText("已提交给研究生",{exact:true})).toBeVisible();
  expect(sent).toHaveLength(1);
  await expect(button(p,"保存本片")).toHaveCount(0);
  await p.getByRole("link",{name:"返回任务"}).click();
  await button(p,"已提交").click();
  await expect(p.getByRole("link",{name:"查看提交稿"})).toBeVisible();
  await button(p,"退出登录").click();
  await login(p,"reviewer");
  await p.getByRole("link",{name:"查看学生稿"}).click();
  await expect(p.getByText("这个边界应该保留吗？",{exact:true})).toBeVisible();
  await expect(p.getByLabel("切片编号")).toHaveValue("8");
  await expect(button(p,"画笔")).toHaveCount(0);
  await button(p,"下一片").click();
  await expect(p.getByLabel("切片编号")).toHaveValue("9");
  await button(p,"定位疑问 1").click();
  await expect(p.getByLabel("切片编号")).toHaveValue("8");
  await expect(p.locator(".volume-active[data-plane=coronal]")).toBeVisible();
  await expect.poll(()=>p.getByTestId("slice-canvas").evaluate((el:HTMLCanvasElement)=>{
    const a=el.getContext("2d")!.getImageData(0,0,el.width,el.height).data;
    let blue=0,box=0;for(let k=0;k<a.length;k+=4){if(a[k+2]-a[k]>50)blue++;if(a[k]>220&&a[k+1]>185&&a[k+2]<135)box++;}
    return blue>20 && box>10;
  })).toBe(true);
  expect(legacy).toEqual([]);
});
test("整例起稿保留多类别查看，另一个会话的旧修订不能覆盖新笔迹",async({page:p,context})=>{
  await assign(p);await start(p,"生成整例初稿");
  await p.getByLabel("修正类别").selectOption("all");
  await expect(button(p,"画笔")).toHaveCount(0);
  await p.getByLabel("修正类别").selectOption("1");
  const other=await context.newPage();await login(other,"student");
  await other.getByRole("link",{name:"继续标注"}).click();
  await expect(other.getByTestId("slice-canvas")).toBeVisible();
  for (const tab of [p,other]) {
    await button(tab,"橡皮").click();await drag(tab);await button(tab,"保存本片").click();
    if(tab===p)await expect(p.getByText("已保存 r1",{exact:true})).toBeVisible();
  }
  await expect(other.getByRole("alert").filter({hasText:"版本已变化"})).toBeVisible();
  await expect(button(other,"提交复核")).toBeDisabled();
  other.once("dialog",dialog=>dialog.accept());
  await button(other,"放弃未保存内容并刷新").click();
  await expect(other.getByText("已保存 r1",{exact:true})).toBeVisible();
});
test("手机登录与非管理员的空收件箱",async({page:p})=>{
  await p.setViewportSize({width:390,height:844});
  await p.goto("/collab");
  for (const role of Object.values(identities)) await expect(button(p,role)).toBeInViewport();
  expect(await p.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await login(p,"doctor");
  await expect(p.getByRole("heading",{name:"终审收件箱"})).toBeVisible();
  await expect(p.getByText("暂无待终审病例")).toBeVisible();
  await expect(button(p,"创建项目")).toHaveCount(0);
  expect(await p.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
test("学生先登录，派单后不必重新登录就能拿到新项目的标签字典",async({page:p,context})=>{
  await login(p,"student");
  await expect(p.getByText("暂无待标注病例")).toBeVisible();
  const admin=await context.newPage();await assign(admin);
  await button(p,"刷新任务").click();
  await p.getByRole("link",{name:"开始标注"}).click();
  await button(p,"手动勾画").click();
  await expect(p.getByTestId("slice-canvas")).toBeVisible();
  await expect(p.getByLabel("修正类别")).toHaveValue("1");
});
test("旧工作台入口、演示角色和缩略图只读当前单据，拒绝越权打开",async({page:p})=>{
  await p.goto("/annotation");
  await expect(p.getByRole("heading",{name:"选择你的身份"})).toBeVisible();
  await expect(p.getByRole("link",{name:"开始标注"})).toHaveCount(0);
  await button(p,"初学者").click();
  await button(p,"登录").click();
  await expect(p.getByRole("heading",{name:"我的标注"})).toBeVisible();
  await button(p,"退出登录").click();
  await assign(p);await start(p,"手动勾画");
  const paths:string[]=[];
  p.on("request",r=>{if(r.url().includes("/api/"))paths.push(r.url());});
  await button(p,"切片缩略图").click();
  await expect(p.locator(".imaging-strip canvas")).toHaveCount(5);
  await expect.poll(()=>p.locator(".imaging-strip canvas").evaluateAll(nodes=>nodes.filter(node=>{
    const canvas=node as HTMLCanvasElement;
    return canvas.getContext("2d")!.getImageData(0,0,1,1).data[3]>0;
  }).length)).toBe(5);
  expect(paths.length).toBeGreaterThanOrEqual(5);
  expect(paths.every(url=>url.includes("/api/collab/v1/assignments/a1/frame"))).toBe(true);
  await p.reload();
  await button(p,"终审医生").click();
  await button(p,"登录").click();
  await expect(p.getByRole("alert")).toContainText("不允许");
  await expect(p.getByTestId("slice-canvas")).toHaveCount(0);
});

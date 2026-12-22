import { test, expect, type Page } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import path from "node:path";
import {mkdtempSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";

const identities={admin:"管理员",student:"初学者",reviewer:"研究生",doctor:"终审医生"};
const button=(p:Page,name:string)=>p.getByRole("button",{name,exact:true});

test("真实协作服务 · 登录派单、跨账号查看同一修订、原框与笔迹",async({page:p,request})=>{
  const fixture=mkdtempSync(path.join(tmpdir(),"zsy-collab-"));
  const server=spawn(process.env.PYTHON||"python",["-u","-B","e2e/fixtures/collab_api.py",fixture],{
    cwd:path.join(__dirname,"../.."), windowsHide:true, stdio:["ignore","pipe","inherit"],
    env:{...process.env,PYTHONUTF8:"1",ZSYY_AGENT_API_KEY:""},
  });
  const passwords=new Map<string,string>();
  const lines=createInterface({input:server.stdout});
  lines.on("line",line=>{
    const [login,password]=line.trim().split(/\s+/);
    if(login in identities && password)passwords.set(login,password);
  });
  const requests:string[]=[];
  p.on("request",r=>{const url=new URL(r.url());if(url.pathname.startsWith("/api/"))requests.push(url.pathname);});
  async function login(role:keyof typeof identities){
    await p.goto("/");
    await button(p,identities[role]).click();
    await expect(p.getByLabel("密码",{exact:true})).toHaveValue("");
    await p.getByLabel("账号",{exact:true}).fill(role);
    await p.getByLabel("密码",{exact:true}).fill(passwords.get(role)!);
    await button(p,"登录").click();
    await expect(button(p,"退出登录")).toBeVisible();
  }
  async function quad(){
    const view=p.locator(".imaging-preview .volume-quad");
    await expect(view.locator(".volume-cell")).toHaveCount(4);
    await expect(view.locator("footer, input[type=range], .surface-controls")).toHaveCount(0);
    const [ax,sag,model,cor]=await Promise.all(["[data-plane=axial]","[data-plane=sagittal]",".volume-overview","[data-plane=coronal]"].map(s=>view.locator(s).boundingBox()));
    expect(ax!.x).toBeLessThan(sag!.x);expect(ax!.y).toBe(sag!.y);
    expect(ax!.x).toBe(model!.x);expect(ax!.y).toBeLessThan(model!.y);
    expect(sag!.x).toBe(cor!.x);expect(model!.y).toBe(cor!.y);
    await expect(p.getByLabel("三维显示来源")).toBeVisible();
    await expect(p.getByRole("heading",{name:"助手复核"})).toBeVisible();
  }
  async function stroke(){
    await p.getByTestId("slice-canvas").scrollIntoViewIfNeeded();
    const r=(await p.getByTestId("slice-canvas").boundingBox())!;
    await p.mouse.move(r.x+r.width*.46,r.y+r.height*.39);
    await p.mouse.down();
    await p.mouse.move(r.x+r.width*.57,r.y+r.height*.54,{steps:8});
    await p.mouse.up();
  }
  try{
    await expect.poll(async()=>{
      if(server.exitCode!==null)throw Error("隔离的 FastAPI 服务未能启动");
      if(passwords.size!==4)return false;
      const resp=await request.get("/api/collab/v1/me");
      return resp.status()===401 && (await resp.json()).code==="UNAUTHENTICATED";
    },{timeout:25000}).toBe(true);
    expect((await request.get("/api/admin/imaging/tasks",{headers:{"X-Demo-Role":"teacher"}})).status()).toBe(401);
    await login("admin");
    await p.getByRole("link",{name:"开始标注",exact:true}).click();
    await expect(p.getByRole("heading",{name:"影像标注工作台"})).toBeVisible();
    const choices=p.getByLabel("标注任务",{exact:true});
    const target=await choices.locator("option").filter({hasText:"合成几何体"}).getAttribute("value");
    await choices.selectOption(target!);
    // Check that the personal editor and all three roles keep the same ITK panes.
    await button(p,"从空白手动勾画").click();
    await expect(p.getByTestId("slice-canvas")).toBeVisible();
    await quad();
    await stroke();
    await button(p,"保存本片").click();
    await expect(p.getByText(/修订历史与回退 · 当前 r1/)).toBeVisible();
    await p.getByRole("link",{name:"开始标注",exact:true}).click();
    await choices.selectOption(target!);
    await p.getByRole("link",{name:"分配此病例"}).click();
    await expect(p.getByText(/分配当前病例/)).toBeVisible();
    await p.getByLabel("项目名称").fill("真实服务交接测试");
    await expect(p.getByLabel("影像数据集").locator("option:checked")).toHaveText("协作联调 · 合成几何体");
    await expect(p.getByLabel("初学者",{exact:true})).toHaveValue("student");
    await p.getByLabel("初稿方法").selectOption("manual_drawing");
    await button(p,"创建项目").click();
    await expect(p.getByText("合成病例 01",{exact:true})).toBeVisible();
    await button(p,"确认派单").click();
    await expect(p.getByRole("status").filter({hasText:"已分配"})).toBeVisible();
    await button(p,"退出登录").click();
    requests.length=0;
    await login("student");
    await p.getByRole("link",{name:"开始标注"}).click();
    const surface=p.waitForResponse(r=>r.url().includes("/surface?"));
    await button(p,"手动勾画").click();
    expect((await surface).status()).toBe(200);
    await expect(p.getByTestId("slice-canvas")).toBeVisible();
    await quad();
    await button(p,"切换到冠状位").click();
    await expect(p.locator(".volume-active[data-plane=coronal]")).toBeVisible();
    await button(p,"上一片").click();
    await expect(p.getByLabel("切片编号")).toHaveValue("8");
    await stroke();
    await button(p,"保存本片").click();
    await expect(p.getByText("已保存 r1",{exact:true})).toBeVisible();
    await quad();
    const suggestion=p.waitForResponse(r=>r.url().endsWith("/preview"));
    await button(p,"去多标").click();
    await stroke();
    const reviewed=await suggestion;
    expect(reviewed.status()).toBe(200);
    expect((await reviewed.json()).base_revision).toBe(1);
    await button(p,"丢弃预览").click();
    await expect(p.getByText("已保存 r1",{exact:true})).toBeVisible();
    await button(p,"框选提问").click();
    await stroke();
    await p.getByLabel("疑问内容").fill("请确认这一处边缘");
    const recorded=p.waitForResponse(r=>r.url().endsWith("/notes"));
    await button(p,"记录疑问").click();
    const {notes,version}=await (await recorded).json();
    expect(notes[0].location).toMatchObject({plane:"coronal",slice_index:7,label_value:1});
    await button(p,"提交复核").click();
    await button(p,"确认提交").click();
    await expect(p.getByText("已提交给研究生",{exact:true})).toBeVisible();
    await button(p,"退出登录").click();
    await login("reviewer");
    const detail=p.waitForResponse(r=>/\/assignments\/[^/?]+$/.test(r.url()));
    await p.getByRole("link",{name:"我的标注"}).click();
    await p.getByRole("link",{name:"继续复核标注"}).click();
    const submitted=await (await detail).json();
    expect(submitted.version).toEqual(version);
    expect(submitted.snapshots.at(-1).version).toEqual(version);
    expect(submitted.notes[0].location).toEqual(notes[0].location);
    await expect(p.getByText("请确认这一处边缘",{exact:true})).toBeVisible();
    await expect(p.getByLabel("切片编号")).toHaveValue("8");
    await quad();
    await expect(button(p,"保存本片")).toBeVisible();
    await expect(p.locator(".volume-overview canvas")).toBeVisible({timeout:10000});
    await p.screenshot({path:test.info().outputPath("reviewer.png")});
    await p.setViewportSize({width:390,height:844});
    await quad();
    expect(await p.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await p.screenshot({path:test.info().outputPath("reviewer-mobile.png")});
    await p.setViewportSize({width:1380,height:900});
    await expect.poll(()=>p.getByTestId("slice-canvas").evaluate((c:HTMLCanvasElement)=>{
      const a=c.getContext("2d")!.getImageData(0,0,c.width,c.height).data;
      let blue=0,gold=0;
      for(let i=0;i<a.length;i+=4){if(a[i+2]-a[i]>50)blue++;if(a[i]>220&&a[i+1]>185&&a[i+2]<135)gold++;}
      return blue>20&&gold>10;
    })).toBe(true);
    const second=p.waitForResponse(r=>r.url().endsWith("/preview"));
    await button(p,"复核学生疑问框").click();
    expect((await second).status()).toBe(200);
    await button(p,"丢弃预览").click();
    await button(p,"橡皮").click();
    await stroke();
    await button(p,"保存本片").click();
    await expect(p.getByText("已保存 r2",{exact:true})).toBeVisible();
    await p.getByLabel("查看修订").selectOption("1");
    await expect(button(p,"画笔")).toHaveCount(0);
    await button(p,"回到最新修订").click();
    await button(p,"提交医生终审").click();
    await button(p,"确认提交").click();
    await expect(p.getByText("已提交给医生",{exact:true})).toBeVisible();
    await button(p,"退出登录").click();
    await login("doctor");
    await p.getByRole("link",{name:"查看送审稿"}).click();
    await expect(p.getByText("请确认这一处边缘",{exact:true})).toBeVisible();
    await quad();
    await expect(p.getByText("已保存 r2",{exact:true})).toBeVisible();
    await expect(button(p,"保存本片")).toHaveCount(0);
    const doctorPreview=p.waitForResponse(r=>r.url().endsWith("/preview"));
    await button(p,"复核学生疑问框").click();
    expect((await doctorPreview).status()).toBe(200);
    await button(p,"丢弃预览").click();
    await button(p,"确认终审通过").click();
    await button(p,"确认通过").click();
    await expect(p.getByText("终审已通过",{exact:true})).toBeVisible();
    const downloaded=p.waitForEvent("download");
    await button(p,"导出终审标注").click();
    expect((await downloaded).suggestedFilename()).toMatch(/^approved-.*-r2\.zip$/);
    await p.getByRole("link",{name:"返回任务"}).click();
    await expect(p.getByText("暂无待终审病例")).toBeVisible();
    await button(p,"历史记录").click();
    await expect(p.getByRole("link",{name:"查看提交稿"})).toBeVisible();
    await button(p,"退出登录").click();
    await login("admin");
    await expect(p.getByText("已终审",{exact:true})).toBeVisible();
    await p.getByRole("link",{name:"我的任务"}).click();
    await button(p,"已提交").click();
    await expect(p.getByText("暂无已交接记录")).toBeVisible();
    await p.getByRole("link",{name:"项目派单"}).click();
    await button(p,"新建项目").click();
    await p.getByLabel("项目名称").fill("整卷自动起稿");
    await p.getByLabel("影像数据集").selectOption({label:"胸部 CT · 双肺轮廓"});
    await p.getByLabel("初稿方法").selectOption("ct_lung_threshold");
    await button(p,"创建项目").click();
    await expect(p.getByRole("heading",{name:"整卷自动起稿"})).toBeVisible();
    p.once("dialog",dialog=>dialog.accept());
    await button(p,"允许视觉模型复核").click();
    await expect(button(p,"关闭视觉模型")).toBeVisible();
    await button(p,"确认派单").click();
    await expect(p.getByRole("status").filter({hasText:"已分配"})).toBeVisible();
    await button(p,"退出登录").click();
    await login("student");
    await p.getByRole("link",{name:"开始标注"}).click();
    const queue=p.waitForResponse(r=>r.url().endsWith("/runs")&&r.request().method()==="POST");
    const auto=p.waitForResponse(r=>r.url().includes("/frame?")&&r.url().includes("plane=axial")&&
      Number(new URL(r.url()).searchParams.get("slice_index"))>0);
    await button(p,"生成整例初稿").click();
    expect((await (await queue).json()).status).toBe("queued");
    await expect(p.getByTestId("slice-canvas")).toBeVisible({timeout:12000});
    await button(p,"Agent 复核").click();
    await p.getByLabel("用自己的话说明意图").fill("检查轮廓");
    await button(p,"发送给视觉模型 API").click();
    await expect(button(p,"仅本次同意并发送")).toBeVisible();
    expect(requests.some(path=>path.endsWith("/ask"))).toBe(false);
    await button(p,"取消发送").click();
    const mask=Buffer.from((await (await auto).json()).mask,"base64");
    expect(mask.includes(1)&&mask.includes(0)).toBe(true);
    expect(requests.some(path=>path.includes("/runs/"))).toBe(true);
    expect(requests.every(path=>/^\/api\/platform\/v1\/projects\/\w+\/vision$/.test(path)||path.startsWith("/api/collab/v1/")||/^\/api\/platform\/v1\/assignments\/\w+\/(surface|preview|history|export)$/.test(path))).toBe(true);
  }finally{
    lines.close();
    if(server.exitCode===null){const stopped=once(server,"exit");server.kill();await stopped;}
    rmSync(fixture,{recursive:true,maxRetries:3});
  }
});

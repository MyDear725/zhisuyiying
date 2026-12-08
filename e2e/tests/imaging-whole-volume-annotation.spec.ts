import { expect, test } from "@playwright/test";

test("select a whole-volume method, follow its job, and reopen both independent versions",async({page})=>{
  // A teammate opening the workbench over plain LAN HTTP has getRandomValues only.
  await page.addInitScript(()=>Object.defineProperty(crypto,"randomUUID",{value:undefined}));
  const brain={task_id:"oasis_local",modality:"MRI",name:"OASIS 脑 MRI",plane:"coronal",labels:{1:"脑室",22:"皮层"}};
  const heart={...brain,task_id:"heart",name:"心脏 MRI"};
  const cases=[{case_id:"b001",name:"脑 MRI 001",task_id:brain.task_id},{case_id:"h001",name:"心脏 001",task_id:heart.task_id}];
  const gray=Buffer.alloc(32*24,100).toString("base64");
  const mask=Buffer.alloc(32*24).toString("base64");
  const method=(id:string,name:string,values:number[])=>({method_id:id,name,target_ids:values,family:"supervised",
    available:true,coverage:{scope:"volume"},prompt_requirements:[]});
  const whole=[method("cortex","皮层模型",[22]),{...method("vent","脑室算法",[1]),family:"traditional"}];
  const unavailable={...method("missing","缺少权重模型",[1,22]),available:false,reason:"尚未安装本地权重文件。"};
  const roi={...method("roi","框内算法",[22]),coverage:{scope:"roi"},prompt_requirements:["box"]};
  const seeded={...method("seed","需选种子整卷",[22]),prompt_requirements:["foreground_point"]};
  const submissions:Record<string,string>[]=[];
  const runs:{case_id:string;task_id:string;method_id:string;run_id:string;status:string;label_version_id:number}[]=[];
  const polls=new Map<string,number>();
  const allowSuccess=new Set<string>();
  await page.route("**/api/**",async route=>{
    const req=route.request(),url=new URL(req.url()),path=url.pathname;
    let data:unknown=[];
    if(path.endsWith("/imaging/tasks"))data={cases,tasks:[heart,brain],runs};
    if(path.endsWith("/methods")) data={methods:url.searchParams.get("task_id")==="heart"?[unavailable,roi]:[roi,seeded,...whole,unavailable]};
    if(path.endsWith("/imaging/frame"))data={image:gray,mask,initial_mask:mask,width:32,height:24,total:3,
      slice_index:Number(url.searchParams.get("slice_index")??1),revision:0,plane:"coronal"};
    if(path.endsWith("/history"))data={history:[]};
    if(path.endsWith("/assistant/capabilities"))data={assistants:[],engines:[]};
    if(req.method()==="POST" && path.endsWith("/segmentation/whole-volume-runs")){
      const body=req.postDataJSON();submissions.push(body);data={run_id:body.request_id,status:"queued"};
    }else if(path.includes("/segmentation/runs/")){
      const rid=path.split("/").pop()!,count=polls.get(rid)??0;
      polls.set(rid,count+1);
      const body=submissions.find(s=>s.request_id===rid)!;
      if(count===0 || !allowSuccess.has(rid))data={run_id:rid,status:"running"};
      else{
        const run={case_id:body.case_id,task_id:body.task_id,method_id:body.method_id,run_id:rid,status:"succeeded",label_version_id:100+submissions.indexOf(body)};
        if(!runs.some(r=>r.run_id===rid))runs.push(run);
        data=run;
      }
    }
    await route.fulfill({json:data});
  });
  await page.goto("/annotation");
  await expect(page.getByLabel("标注任务")).toHaveValue(brain.task_id);
  await expect(page.getByRole("radio",{name:/缺少权重模型/})).toBeDisabled();
  await expect(page.getByText("尚未安装本地权重文件。")).toBeVisible();
  await expect(page.getByRole("radio",{name:/框内算法|需选种子/})).toHaveCount(0);
  await expect(page.getByRole("radio",{name:/皮层模型/})).toBeChecked();
  const first=page.getByRole("button",{name:"一键分割整例"});
  for(const [index,m] of whole.entries()){
    await page.getByRole("radio",{name:new RegExp(m.name)}).check();
    await first.click();
    await expect(page.getByText("已排队，等待分割整例…")).toBeVisible();
    await expect(page.getByLabel("选择病例")).toBeDisabled();
    await expect(page.getByText("正在分割整例，完成后将打开编辑器…")).toBeVisible();
    allowSuccess.add(submissions[index].request_id);
    await expect(page.getByRole("heading",{name:"单框纠错"})).toBeVisible();
    await expect(page.getByLabel("修正类别")).toHaveValue(String(m.target_ids[0]));
    const input=submissions[index];
    expect(input.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
    expect(Object.keys(input).sort()).toEqual(["case_id","method_id","request_id","task_id"]);
    expect(input).toMatchObject({case_id:"b001",method_id:m.method_id,task_id:brain.task_id});
    await page.goto("/annotation");
    await expect(page.getByRole("button",{name:new RegExp("版本 #"+(100+index))})).toBeVisible();
  }
  expect(new Set(submissions.map(s=>s.request_id)).size).toBe(2);
  await page.getByLabel("标注任务").selectOption(heart.task_id);
  await expect(first).toBeDisabled();
  await expect(page.getByText("这个病例暂无可运行的整例分割方法。")).toBeVisible();
  await page.goto("/annotation?tab=records");
  await page.getByRole("button",{name:/cortex · 版本 #100/}).click();
  await expect(page).toHaveURL(/imaging_version=100/);
  await expect(page.getByRole("heading",{name:"单框纠错"})).toBeVisible();
});

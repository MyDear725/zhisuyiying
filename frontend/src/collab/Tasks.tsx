import { useEffect, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import type { Assignment, Run } from "../../../contracts/collab/v1/contracts";
import { demo, problem, stateNames } from "./client";
import { Pending, Status, useRead, useWrite, type Workspace } from "./shared";
import Editor from "./Editor";

const titles={student:"我的任务",reviewer:"复核收件箱",doctor:"终审收件箱"};
const empty={student:"暂无待标注病例",reviewer:"暂无待复核病例",doctor:"暂无待终审病例"};
const mine=(a:Assignment,user:string)=>a.state!=="finalized"&&a.owner_id===user;
export function Inbox({user,api,projects,datasets,refreshCatalog}:Workspace&{refreshCatalog:()=>void}){
  const result=useRead(s=>api.inbox(s),user.user_id);
  const [params,changeTab]=useSearchParams();
  const history=params.get("view")==="history";
  const setHistory=(on:boolean)=>changeTab(on?{view:"history"}:{});
  // An admin's mine=false list also includes redacted progress for other students.
  const mineByRole={student:"student_id",reviewer:"reviewer_id",doctor:"doctor_id"} as const;
  const personal=result.data?.items.filter(a=>a[mineByRole[user.role]]===user.user_id)??[];
  const active=personal.filter(a=>mine(a,user.user_id));
  const reviewerRecords=user.role==="reviewer" && history;
  const rows=history?personal.filter(a=>a.version&&(reviewerRecords||!mine(a,user.user_id))):active;
  const refresh=()=>{result.refresh();refreshCatalog();};
  useEffect(()=>{
    const onFocus=()=>{result.refresh();refreshCatalog();};
    window.addEventListener("focus",onFocus);
    return ()=>window.removeEventListener("focus",onFocus);
  },[result.refresh,refreshCatalog]);
  return <div className="co-sheet">
    <div className="co-heading"><div><div className="co-eyebrow">WORKLIST</div><h1>{reviewerRecords?"我的标注":titles[user.role]}</h1></div>
      <button onClick={refresh} disabled={result.loading}>刷新任务</button></div>
    <div className="co-tabs">
      <button aria-pressed={!history} onClick={()=>setHistory(false)}>待我处理 · {active.length}</button>
      <button aria-pressed={history} onClick={()=>setHistory(true)}>{user.role==="student"?"已提交":user.role==="reviewer"?"我的标注":"历史记录"}</button>
    </div>
    {!result.data?<Pending state={result}/>:!rows.length?<section className="co-panel co-empty">
      <h2>{history?"暂无已交接记录":empty[user.role]}</h2>
      <p>{history?"你交接过的病例会保留在这里。":user.role==="student"?"管理员派单后，病例会出现在这里。":
        user.role==="reviewer"?"学生提交后，可从这里打开标注与疑问。":"研究生送审后，病例会出现在这里。"}</p>
    </section>:rows.map(a=>{
      const project=projects.find(p=>p.project_id===a.project_id);
      const name=datasets.find(d=>d.task_id===a.task_id&&d.dataset_id===project?.dataset_id)?.name;
      const label=user.role==="reviewer"&&a.can_edit?"继续复核标注":history?"查看提交稿":user.role==="reviewer"?"查看学生稿":user.role==="doctor"?"查看送审稿":a.version?"继续标注":"开始标注";
      return <section key={a.assignment_id} className="co-panel co-row">
        <div><span className="co-muted">{project?.name??a.project_id}　/　{name??a.task_id}</span>
          <h2>{a.case_id}</h2><Status>{stateNames[a.state]}</Status>
          <span className="co-muted">　{a.notes.length} 条批注{a.version?" · r"+a.version.revision:""}</span>
        </div>
        <Link state={{history}} className={history?"co-quiet":"co-primary"} to={"/collab/task/"+encodeURIComponent(a.assignment_id)}>{label}</Link>
      </section>;
    })}
  </div>;
}

function Start({a,api,datasets,projects,refresh,user}:Workspace&{a:Assignment;refresh:()=>void}) {
  const project=projects.find(p=>p.project_id===a.project_id);
  const methods=datasets.find(d=>d.task_id===a.task_id&&d.dataset_id===project?.dataset_id)?.methods;
  const model=methods?.find(m=>m.method_id===project?.method_id&&m.method_id!=="manual_drawing");
  const manual=methods?.find(m=>m.method_id==="manual_drawing");
  const [run,setRun]=useState<Run>();
  const [failure,fail]=useState("");
  const [attempt,retry]=useState(0);
  const write=useWrite();
  useEffect(()=>{
    if(!run || run.status==="failed")return;
    if(run.status==="ready"){refresh();return;}
    const abort=new AbortController();
    const timer=setTimeout(()=>{
      api.run(a.assignment_id,run.run_id,abort.signal).then(r=>{if(!abort.signal.aborted)setRun(r);})
        .catch(e=>{if(!abort.signal.aborted)fail(problem(e));});
    },1200);
    return ()=>{clearTimeout(timer);abort.abort();};
  },[run,attempt,api,a.assignment_id,refresh]);
  const busy=write.busy||!!(run&&run.status!=="failed");
  function start(method_id:string) {
    void write.run(async()=>{
      fail("");setRun(await api.start(a.assignment_id,{method_id,expected_lock_version:a.lock_version}));
    });
  }
  if(!mine(a,user.user_id)||user.role!=="student"||a.state!=="assigned")return <p>当前没有可查看的标注版本。</p>;
  return <section className="co-panel">
    <h2>选择起稿方式</h2>
    <p className="co-muted">{demo?"演练使用预设几何掩码，未运行真实模型。":
      model?.available?"可先生成整例分割，也可从空白开始。":model?"项目指定的自动方法暂不可用，可先手动勾画。":"本项目使用手动勾画，保存后可以继续标注。"}</p>
    <div className="co-start">
      {model&&<div><h3>{model.name}</h3><p>{model.available?"生成整例分割后，逐片检查和修正。":model.reason}</p>
        <button className="co-primary" disabled={busy||!model.available} onClick={()=>start(model.method_id)}>生成整例初稿</button></div>}
      <div><h3>空白标注</h3><p>{manual&&!manual.available?manual.reason:"从空白掩码开始，自主勾画每个结构。"}</p>
        <button disabled={busy||manual?.available===false} onClick={()=>start("manual_drawing")}>手动勾画</button></div>
    </div>
    {busy&&!failure&&<p role="status">{run?.status==="queued"?"已排队，等待生成整例初稿…":run?.status==="running"?"正在生成整例初稿…":"正在准备初稿，请稍候…"}</p>}
    {failure&&<p className="co-alert" role="alert">{failure}<button onClick={()=>{fail("");retry(x=>x+1);}}>继续查询</button></p>}
    {write.error&&<p className="co-alert" role="alert">{write.error}<button onClick={refresh}>刷新工作单</button></p>}
    {run?.status==="failed"&&<p className="co-alert" role="alert">{run.reason||"起稿失败，可改用手绘。"}</p>}
  </section>;
}

export function Task(props:Workspace&{safeToLeave:()=>boolean}) {
  const {id=""}=useParams();
  const back=useLocation().state?.history?"/collab/inbox?view=history":"/collab/inbox";
  const {api,projects}=props;
  const result=useRead(s=>api.detail(id,s),id);
  const a=result.data;
  const project=projects.find(p=>p.project_id===a?.project_id);
  if(a?.version)return <div className="guided-editor imaging-page team-editor">
    <header className="editor-heading">
      <div><span className="eyebrow">{project?.name??a.project_id} · {stateNames[a.state]}</span><h1>{a.case_id}</h1></div>
      <Link className="btn" to={back} aria-label="返回任务" onClick={e=>{if(!props.safeToLeave())e.preventDefault();}}>← 返回任务</Link>
    </header>
    <Editor key={id} {...props} a={a} update={result.replace}/>
  </div>;
  return <div className="co co-integrated"><div className="co-sheet">
    <div className="co-heading">
      <div><Link to={back} aria-label="返回任务" onClick={e=>{if(!props.safeToLeave())e.preventDefault();}}>← 返回任务</Link>
        <h1>{a?.case_id??"病例标注"}</h1></div>
      {a&&<div className="co-actions"><span>{project?.name??a.project_id}</span><Status>{stateNames[a.state]}</Status></div>}
    </div>
    {!a?<Pending state={result}/>:<Start {...props} a={a} key={id} refresh={result.refresh}/>}
  </div></div>;
}

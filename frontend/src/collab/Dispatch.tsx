import { Link, useLocation } from "react-router-dom";
import { api as platform } from "../lib/api";
import { useState } from "react";
import type { Project, User } from "../../../contracts/collab/v1/contracts";
import { demo, roleNames, stateNames } from "./client";
import { Pending, Status, useRead, useWrite, type Workspace } from "./shared";

type CaseLink={caseId:string;taskId:string;datasetId?:string;name:string};
function useCaseLink():CaseLink|undefined {
  return useLocation().state?.assignmentCase;
}
const roles=["student","reviewer","doctor"] as const;
type Members=Record<User["role"],string>;
function initial(users:User[]):Members{
  const byRole=(role:User["role"])=>{
    const matches=users.filter(u=>u.role===role);
    const regular=matches.filter(u=>!u.is_admin);
    if(regular.length===1)return regular[0].user_id;
    return matches.length===1?matches[0].user_id:"";
  };
  return {student:byRole("student"),reviewer:byRole("reviewer"),doctor:byRole("doctor")};
}
function Team({users,team,set}:{users:User[];team:Members;set:(v:Members)=>void}){
  return <div className="co-fields">{roles.map(role=><label key={role}>{roleNames[role]}
    <select required aria-label={roleNames[role]} value={team[role]} onChange={e=>set({...team,[role]:e.target.value})}>
      <option value="">请选择{roleNames[role]}</option>
      {users.filter(u=>u.role===role).map(u=><option key={u.user_id} value={u.user_id}>
        {u.display_name}{u.is_admin?"（兼管理员）":""} · {u.user_id}
      </option>)}
    </select></label>)}</div>;
}

function NewProject({api,datasets,users,done}:Workspace&{users:User[];done:(p:Project)=>void}){
  const [name,setName]=useState("");
  const target=useCaseLink();
  const [dsIndex,setIndex]=useState(0);
  const ds=datasets[dsIndex];
  const [method,pick]=useState("");
  const [team,set]=useState(()=>initial(users));
  const [extras,setExtras]=useState<string[]>([]);
  const write=useWrite();
  if(!ds)return <p className="co-panel">协作库中暂无可用数据集，请联系管理员检查当前服务的数据目录和任务配置。</p>;
  const methods=ds.methods;
  const chosen=method||methods.find(m=>m.available&&m.method_id!=="manual_drawing")?.method_id
    ||methods.find(m=>m.available)?.method_id;
  const more=users.filter(u=>!Object.values(team).includes(u.user_id));
  return <form className="co-panel" onSubmit={e=>{
    e.preventDefault();
    if(!chosen||!name.trim())return;
    void write.run(async()=>done(await api.create({name:name.trim(),dataset_id:ds.dataset_id,task_id:ds.task_id,
      method_id:chosen,member_ids:Array.from(new Set([...Object.values(team),...extras]))})));
  }}>
    <h2>新建项目</h2>
    <div className="co-fields">
      <label>项目名称<input required value={name} onChange={e=>setName(e.target.value)} placeholder="例如，脑影像学习组"/></label>
      <label>影像数据集<select disabled={!!target&&datasets.length===1} value={dsIndex} onChange={e=>{setIndex(+e.target.value);pick("");}}>
        {datasets.map((d,i)=><option key={i} value={i}>{d.name}{datasets.some(other=>other!==d&&other.name===d.name)?" · "+d.dataset_id:""}</option>)}</select></label>
      <label>初稿方法<select required value={chosen??""} onChange={e=>pick(e.target.value)}>
        {!chosen&&<option value="">暂无可用方法</option>}
        {methods.map(m=><option key={m.method_id} value={m.method_id} disabled={!m.available}>{m.name}{!m.available?" · "+m.reason:""}</option>)}</select></label>
    </div>
    <hr/>
    <h2>项目成员</h2><p className="co-muted">每例由一名学生负责，提交后由研究生复核，再交给医生终审。</p>
    <Team team={team} set={set} users={users}/>
    {!!more.length && <details><summary>添加其他项目成员</summary>
      {more.map(u=><label key={u.user_id}><input type="checkbox" checked={extras.includes(u.user_id)}
        onChange={e=>setExtras(e.target.checked?[...extras,u.user_id]:extras.filter(id=>id!==u.user_id))}/>
        {u.display_name} · {roleNames[u.role]}</label>)}</details>}
    {write.error&&<p role="alert" className="co-alert">{write.error}</p>}
    <div className="co-end"><button className="co-primary" disabled={write.busy||!chosen||!name.trim()}>创建项目</button></div>
  </form>;
}

function Assign({project,api,users,datasets,integrated,refresh}:{project:Project;users:User[];refresh:()=>void}&Pick<Workspace,"api"|"datasets"|"integrated">){
  const members=users.filter(u=>project.member_ids.includes(u.user_id));
  const [team,set]=useState(()=>initial(members));
  const target=useCaseLink();
  const [selected,choose]=useState(target?.caseId??"");
  const [sent,report]=useState("");
  const ds=datasets.find(d=>d.task_id===project.task_id&&d.dataset_id===project.dataset_id);
  const {project_id:id}=project;
  const result=useRead(s=>Promise.all([api.samples(id,s),api.inbox(s,id)]),id);
  const write=useWrite();
  const names=(uid:string)=>users.find(u=>u.user_id===uid)?.display_name??uid;
  if(!result.data)return <Pending state={result}/>;
  const [samples,assigned]=result.data;
  const choices=samples.items.filter(c=>!c.assigned);
  const sample=target?choices.find(c=>c.case_id===target.caseId):choices.find(c=>c.case_id===selected)??choices[0];
  return <>
    {sent&&<div className="co-success" role="status">{sent}</div>}
    <section className="co-panel">
      <div className="co-row"><div><h2>{project.name}</h2><p className="co-muted">{ds?.name} · {ds?.methods.find(m=>m.method_id===project.method_id)?.name??project.method_id}</p></div>
      <button disabled={result.loading||write.busy} onClick={result.refresh}>刷新进度</button></div>
      <hr/>
      {integrated&&<div className="co-row co-vision">
        <div><strong>{project.external_allowed?"可申请视觉模型复核":"仅本地复核"}</strong>
          <p className="co-muted">开启后，当前处理人仍需逐次同意，才会发送切片、邻片、标注和指令。</p></div>
        <button disabled={write.busy} onClick={()=>{
          if(!project.external_allowed&&!window.confirm("确认本项目获准向配置的视觉模型发送影像和标注？开启后，成员仍需逐次授权。"))return;
          void write.run(async()=>{
            await platform.post("/api/platform/v1/projects/"+encodeURIComponent(id)+"/vision",{enabled:!project.external_allowed});
            refresh();
          });
        }}>{project.external_allowed?"关闭视觉模型":"允许视觉模型复核"}</button>
      </div>}
      {sample?<form onSubmit={e=>{
        e.preventDefault();report("");
        void write.run(async()=>{
          try{
            const a=await api.assign(id,{case_id:sample.case_id,student_id:team.student,reviewer_id:team.reviewer,doctor_id:team.doctor});
            report(sample.display_name+" 已分配给 "+names(a.student_id)+"，提交后由 "+names(a.reviewer_id)+" 复核。");choose("");
          }finally{result.refresh();}
        });
      }}>
        <h3>未分配病例 · {choices.length}</h3>
        <div className="co-cases">{(target?[sample]:choices).map(c=><label key={c.case_id}>
          <input type="radio" name="case" checked={c.case_id===sample.case_id} onChange={()=>choose(c.case_id)}/>
          <span>{c.display_name}</span><small>{c.sequence}{c.age_months!=null?" · "+c.age_months+" 月龄":""}</small>
        </label>)}</div>
        <Team team={team} set={set} users={members}/>
        <div className="co-end"><button className="co-primary" disabled={write.busy||result.loading}>确认派单</button></div>
      </form>:<p className="co-muted">{target?"此病例已分配或不在当前项目范围内。可查看下方进度或切换项目。":"当前没有未分配病例。"}</p>}
      {write.error&&<p className="co-alert" role="alert">{write.error}</p>}
    </section>
    <section className="co-panel">
      <h2>已分配 · {assigned.items.length}</h2>
      {!assigned.items.length&&<p className="co-muted">派单后可在这里跟踪每例的进度。</p>}
      {assigned.items.map(a=><div className="co-row co-line" key={a.assignment_id}>
        <b>{a.case_id}</b><span>{names(a.student_id)}　→　{names(a.reviewer_id)}　→　{names(a.doctor_id)}</span>
        <Status>{stateNames[a.state]}</Status></div>)}
    </section>
  </>;
}
export default function Dispatch(props:Workspace&{refresh:()=>void}){
  const [id,select]=useState("");
  const [creating,create]=useState(false);
  const users=useRead(props.api.users,props.user.user_id);
  const target=useCaseLink();
  const matches=(d:{task_id:string;dataset_id:string})=>!target||
    (d.task_id===target.taskId&&(!target.datasetId||target.datasetId===d.dataset_id));
  const projects=props.projects.filter(matches);
  const project=projects.find(p=>p.project_id===id)??projects[0];
  return <div className="co-sheet">
    <div className="co-heading"><div><div className="co-eyebrow">PROJECTS</div><h1>项目派单</h1></div>
      {props.integrated&&<div className="co-actions">
        <Link className="co-quiet" to="/annotation">打开影像标注工作台</Link>
        <Link className="co-quiet" to="/reference">查看影像档案</Link>
      </div>}
      {project&&<div className="co-actions">{!creating&&<select aria-label="当前项目" value={project.project_id} onChange={e=>select(e.target.value)}>
        {projects.map(p=><option key={p.project_id} value={p.project_id}>{p.name}</option>)}</select>}
        <button onClick={()=>create(!creating)}>{creating?"取消新建":"新建项目"}</button></div>}
    </div>
    {target&&<div className="co-success co-handoff">
      <div><b>分配当前病例 · {target.name||target.caseId}</b><br/>
        {project&&!creating?"选择匹配的项目和成员，确认后派单。":"先为此数据集创建项目，再确认派单。"}个人标注版本保持不变。</div>
      <Link to="/collab/dispatch" replace>查看全部项目</Link>
    </div>}
    {!users.data?<Pending state={users}/>:creating||!project?
      <NewProject {...props} datasets={props.datasets.filter(matches)} users={users.data.items.filter(u=>!demo||!u.is_admin)} done={p=>{select(p.project_id);create(false);props.refresh();}}/>:
      <Assign {...props} project={project} users={users.data.items} key={project.project_id}/>}
  </div>;
}

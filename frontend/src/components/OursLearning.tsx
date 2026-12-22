import { workspaceFetch } from "../lib/api";
import { useEffect, useState } from "react";
import { api, getRole } from "../lib/api";
import { message, type ImagingRun } from "../lib/imaging";

interface Job {
  id:number; generation:number; status:"queued"|"training"|"predicting"|"failed"|"published";
  reason?:string; head_sha?:string; next_run?:ImagingRun;
  receipt?:{loss_before:number;loss_after:number;parameters:number;replay_voxels:number;changed_voxels_128:number;
    device_name?:string; peak_alloc_mib?:number; training_stage_seconds?:number; prediction_stage_seconds?:number;
    elapsed_seconds?:number};
}
interface Options {
  age_group:string; generation:number; parent_id:number|null; blocked?:string; job?:Job;
  choices:{case_id:string;name:string;months:number}[];
}
interface Props {
  path:string; revision:number; completed:boolean; disabled:boolean; unsaved:boolean;
  onOpen:(run:ImagingRun)=>void; onRefresh:()=>void;
  action:(key:string,fn:()=>Promise<void>)=>Promise<void>;
}

async function download(path:string,name:string) {
  const response=await workspaceFetch(path,{headers:{"X-Demo-Role":getRole()}});
  if(!response.ok) {
    const data=await response.json().catch(()=>({}));
    throw new Error(data.detail || "导出失败，请检查本地模型包和磁盘空间。");
  }
  const url=URL.createObjectURL(await response.blob());
  const a=document.createElement("a");
  a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}

export function OursLearning({path,revision,completed,disabled,unsaved,onOpen,onRefresh,action}:Props){
  const [data,setData]=useState<Options>();
  const [checked,setChecked]=useState(false);
  const [next,setNext]=useState("");
  const [error,setError]=useState("");
  const [reload,setReload]=useState(0);
  const [packing,setPacking]=useState(false);

  useEffect(()=>{
    const abort=new AbortController();
    let timer:number|undefined;
    async function load(){
      try{
        const result=await api.get<Options>(path,abort.signal);
        if(abort.signal.aborted)return;
        setData(result);setError("");
        setNext(result.choices[0]?.case_id ?? "");
        setChecked(false);
        if(result.job && ["queued","training","predicting"].includes(result.job.status)){
          timer=window.setTimeout(load,1500);
        }
      }catch(e){if(!abort.signal.aborted)setError(message(e));}
    }
    void load();
    return ()=>{abort.abort();window.clearTimeout(timer);};
  },[path,revision,completed,reload]);

  const job=data?.job;
  const published=job?.status==="published";
  const pending=job && !published && job.status!=="failed";
  const refresh=()=>{setChecked(false);setData(undefined);setError("");setReload(n=>n+1);};
  function submit(){
    if(!checked || !data || disabled || unsaved)return;
    void action("learning",async()=>{
      try{
        const result=await api.post<Options>(path,{
          expected_revision:revision, confirmed:true, next_case:next||null, parent_id:data.parent_id,
        });
        setChecked(false);setData(result);setReload(n=>n+1);
        if(!completed)onRefresh();
      }catch(e){setError(message(e));setChecked(false);}
    });
  }

  return <section className="imaging-control-section ours-learning" aria-label="逐例微调">
    <h3>Ours · 逐例微调</h3>
    {error && <><p role="alert" className="guide-error">{error}</p>
      <button className="btn" onClick={refresh}>重新读取进度</button></>}
    {!data && !error && <p role="status">正在核对月龄组和标注版本…</p>}
    {data && !error && <>
      <p className="ours-round">{data.age_group} · {job && job.status!=="failed" ? "第 "+job.generation+" 轮" :
        (data.generation ? "沿用本组第 "+data.generation+" 轮权重" : "从原始权重开始")}</p>
      {pending && <p role="status">{job.status==="queued"?"已确认整例，等待模型空闲…":
        job.status==="training"?"正在本机微调分割输出层…":"已完成微调，正在用新权重生成下一例…"}
        可离开页面，稍后从「我的标注」查看进度。</p>}
      {job?.status==="failed" && <p role="alert" className="guide-error">{job.reason} 已保留确认的标注，原权重不变。</p>}
      {data.blocked && <><p>{data.blocked}</p><button className="btn" onClick={refresh}>刷新状态</button></>}
      {!published && !pending && !data.blocked && <>
        <label className="field">下一例
          <select value={next} disabled={disabled} onChange={e=>{setNext(e.target.value);setChecked(false);}}>
            {data.choices.map(c=><option key={c.case_id} value={c.case_id}>{c.name} · {c.months} 月</option>)}
            <option value="">仅更新权重，结束本轮</option>
          </select>
        </label>
        <p>{data.choices.length?"仅列出同组未开始的 T1 样本。":"本组没有未开始的 T1 样本。"}保留原始权重，新初稿仍需复核。</p>
        <details><summary>微调哪一层？在哪里运行？</summary>
          <p>只更新分割输出层的 891 个参数。编码器、3D 适配器和其余层保持冻结。计算在平台后端完成，优先使用 CUDA 显卡，无 CUDA 时使用 CPU。</p>
        </details>
        {unsaved && <p role="status">请先保存或丢弃当前修改。</p>}
        <label className="ours-confirm"><input type="checkbox" checked={checked}
          disabled={disabled || unsaved} onChange={e=>setChecked(e.target.checked)}/>
          <span>我已逐类核对整例，确认将修订 r{revision} 用于本平台微调。</span></label>
        <button className="btn btn-primary" disabled={!checked || disabled || unsaved} onClick={submit}>
          {next?"确认整例并微调，生成下一例":"确认整例并微调"}</button>
      </>}
      {job && published && <>
        <p role="status">已用 {job.generation} 例确认标注更新权重。{job.next_run?"下一例初稿已生成。":"已结束本轮。"}</p>
        {job.receipt?.device_name && <p>后端 · {job.receipt.device_name} · {job.receipt.elapsed_seconds} 秒</p>}
        {job.next_run && <button className="btn btn-primary" disabled={disabled}
          onClick={()=>onOpen(job.next_run!)}>打开下一例 · {job.next_run.completed?"已完成":"继续复核"}</button>}
        {job.receipt && <details><summary>查看本轮训练记录</summary>
          {job.receipt.training_stage_seconds!=null && <p>微调阶段 {job.receipt.training_stage_seconds} 秒
            {job.receipt.prediction_stage_seconds!=null && " · 生成初稿 "+job.receipt.prediction_stage_seconds+" 秒"}（不含排队和提交检查）</p>}
          {job.receipt.peak_alloc_mib!=null && <p>微调进程的 PyTorch 显存分配峰值 {job.receipt.peak_alloc_mib} MiB</p>}
          <p>训练损失 {job.receipt.loss_before.toFixed(5)} → {job.receipt.loss_after.toFixed(5)}。仅反映本例拟合情况，不能说明下一例 Dice 提升。</p>
          <p>输出层 {job.receipt.parameters} 个参数 · 上一例复习 {job.receipt.replay_voxels} 个体素</p>
          <p>输出层 SHA-256 · {job.head_sha}</p>
        </details>}
        <button className="btn" disabled={packing || disabled} onClick={async()=>{
          setPacking(true);
          try{await download(path+"/bundle","ours-"+data.age_group+"-round-"+job.generation+".zip");}
          catch(e){setError(message(e));}finally{setPacking(false);}
        }}>{packing?"正在打包…":"下载本组权重与精修数据集"}</button>
        <p>含截至本轮的私有原图、确认标签和训练清单。请保存在授权设备上。</p>
      </>}
    </>}
  </section>;
}

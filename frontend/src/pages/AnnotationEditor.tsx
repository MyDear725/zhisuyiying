import { useEffect, useMemo, useRef, useState } from "react";
import { SliceViewer, type SliceViewerHandle, type Tool } from "../components/SliceViewer";
import { api, type SlicePayload } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import { defaultWL } from "../lib/render";

export interface AnnotationCase { id:string; dataset_id:string; dataset_name:string; target:string; plane:string; initial_slice:number; n_slices:number; shape:number[]; reference_note:string }
export interface AnnotationRun { id:string; case_id:string; method:string; status:string; error?:string; label_version_id?:number; reviewed_label_id?:number; resume_slice?:number }
interface LabelSlice extends SlicePayload { mask:string; dataset_gt_mask?:string }

export default function AnnotationEditor({item,run,medsam,onBack,onFinished}:{item:AnnotationCase;run:AnnotationRun;medsam:boolean;onBack:()=>void;onFinished:()=>void}) {
 const [labelId,setLabelId]=useState(run.reviewed_label_id??run.label_version_id!);
 const [finished,setFinished]=useState(!!run.reviewed_label_id);
 const [index,setIndex]=useState(run.resume_slice??item.initial_slice);
 const [slice,setSlice]=useState<LabelSlice|null>(null);
 const [mask,setMask]=useState<Uint8Array|null>(null);
 const [version,setVersion]=useState(0);
 const [tool,setTool]=useState<Tool>(medsam?"box":"brush");
 const [brush,setBrush]=useState(3);
 const [box,setBox]=useState<number[]|null>(null);
 const [dirty,setDirty]=useState(false);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState(finished?"这次标注已完成，可以下载结果。":medsam?"在影像上拖出一个框，松手后我会帮你勾画这一片。":"已生成参考轮廓。需要时用画笔或橡皮修正。");
 const [question,setQuestion]=useState("接下来该怎么做？");const [help,setHelp]=useState("");
 const [showReference,setShowReference]=useState(false);
 const [showMask,setShowMask]=useState(true);
 const undo=useRef<Uint8Array|null>(null);const viewer=useRef<SliceViewerHandle>(null);const guard=useRef(false);
 const wl=useMemo(()=>slice?defaultWL(slice):{window:1,level:0},[slice]);
 useEffect(()=>{
  let alive=true;setSlice(null);setMask(null);setBox(null);undo.current=null;setShowReference(false);
  api.get<LabelSlice>(`/api/admin/labels/${labelId}/slices/${index}`).then(s=>{if(alive){setSlice(s);setMask(b64ToBytes(s.mask));setVersion(v=>v+1);setDirty(false);}}).catch(e=>{if(alive)setError(e.message);});
  return()=>{alive=false;};
 },[labelId,index]);
 useEffect(()=>{
  const warn=(e:BeforeUnloadEvent)=>{if(dirty||busy){e.preventDefault();e.returnValue="";}};
  const nav=(e:MouseEvent)=>{if((dirty||busy)&&(e.target as HTMLElement).closest("a")){e.preventDefault();e.stopPropagation();setError("请先保存草稿，再离开当前标注。");}};
  window.addEventListener("beforeunload",warn);document.addEventListener("click",nav,true);
  return()=>{window.removeEventListener("beforeunload",warn);document.removeEventListener("click",nav,true);};
 },[dirty,busy]);
 const save=async(value=mask)=>{if(!value||!slice)return;await api.put(`/api/admin/labels/${labelId}/slices/${index}`,{height:slice.height,width:slice.width,mask:bytesToB64(value)});setDirty(false);};
 const action=async(fn:()=>Promise<void>)=>{if(guard.current)return;guard.current=true;setBusy(true);setError("");try{await fn();}catch(e){setError((e as Error).message);setNotice("操作没有完成，请查看提示后重试。已有草稿仍保留。");}finally{guard.current=false;setBusy(false);}};
 const changeSlice=(next:number)=>{if(next<0||next>=item.n_slices||next===index)return;void action(async()=>{if(dirty)await save();setIndex(next);});};
 const segment=(selection:number[])=>void action(async()=>{
  if(dirty)await save();setNotice("正在分析你框选的区域，通常需要几秒…");
  const output=await api.post<{mask:string;elapsed_s:number;foreground_pixels:number}>(`/api/admin/labels/${labelId}/slices/${index}/medsam`,{box:selection});
  undo.current=mask?.slice()??null;const predicted=b64ToBytes(output.mask);setMask(predicted);setVersion(v=>v+1);setDirty(true);await save(predicted);
  setNotice(output.foreground_pixels?`MedSAM 已完成勾画（模型用时 ${output.elapsed_s} 秒）。轮廓已存为草稿，可以用画笔修正。`:"模型没有找到前景。试着重新框选，或改用画笔。");
 });
 const finish=()=>void action(async()=>{if(dirty)await save();const result=await api.post<{id:number}>(`/api/admin/labels/${labelId}/approve`,{note:"用户在引导工作台确认；仅对已处理切片负责。"});setFinished(true);setLabelId(result.id);setNotice("标注已完成。下载文件，或返回选择下一例。");onFinished();});
 const download=()=>void action(async()=>{if(dirty)await save();const r=await fetch(`/api/admin/labels/${labelId}/export`,{headers:{"X-Demo-Role":"teacher"}});if(!r.ok){const d=await r.json();throw new Error(d.detail??"下载失败");}const url=URL.createObjectURL(await r.blob());const a=document.createElement("a");a.href=url;a.download=`${item.id}_annotation.zip`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
 const toggleReference=()=>void action(async()=>{if(showReference){setShowReference(false);return;}const r=await api.get<LabelSlice>(`/api/admin/labels/${labelId}/slices/${index}?include_gt=true`);setSlice(s=>s?{...s,dataset_gt_mask:r.dataset_gt_mask}:s);setShowReference(true);});
 const overlays=useMemo(()=>showReference&&slice?.dataset_gt_mask?[{labels:b64ToBytes(slice.dataset_gt_mask),palette:{},contour:[{value:1,color:"#f0d38c"}]}]:[],[showReference,slice]);
 return <div className="guided-editor">
  <div className="editor-heading"><button className="btn" disabled={busy} onClick={()=>void action(async()=>{if(dirty)await save();onBack();})}>← 返回影像列表</button><div><h1>{item.dataset_id==="oasis_local"?"OASIS 全脑影像":"海马影像"}</h1><p>{item.id} · {finished?"已完成":"标注中"}</p></div><span className="editor-state">{busy?"处理中":dirty?"有修改 · 完成时自动保存":"草稿已保留"}</span></div>
  <div className="guide-message" role="status"><span className="assistant-avatar">溯</span><div><strong>标注助手</strong><p>{busy?"正在处理，请稍候。":notice}</p></div></div>
  {error&&<div className="guide-error" role="alert">{error}</div>}
  <div className="guided-edit-grid"><section className="image-stage"><div className="image-stage-top"><span>{item.plane==="coronal"?"冠状面":"矢状面"} · 第 {index+1} / {item.n_slices} 片</span><button onClick={()=>viewer.current?.fit()}>适应窗口</button></div>
   <SliceViewer ref={viewer} image={slice} wl={wl} mask={mask} maskVersion={version} showMask={showMask} editable={!busy&&!finished} tool={tool} brushSize={brush} box={box} onBoxChange={setBox} onBoxComplete={segment}
    onStrokeStart={()=>{undo.current=mask?.slice()??null;}} onStrokeCancel={()=>{if(undo.current){setMask(undo.current.slice());setVersion(v=>v+1);}}}
    onStrokeEnd={changed=>{if(changed){setDirty(true);setVersion(v=>v+1);}}} orientation={slice?.orientation} overlays={overlays} className="guided-viewer" label={finished?"已确认轮廓":tool==="box"?"拖出矩形框，松手开始AI勾画":"直接在影像上修正轮廓"}/>
   <div className="slice-navigation"><button disabled={busy||!slice||index===0} onClick={()=>changeSlice(index-1)}>上一片</button><input aria-label="切片位置" type="range" min={0} max={item.n_slices-1} value={index} disabled={busy||!slice} onChange={e=>changeSlice(Number(e.target.value))}/><button disabled={busy||!slice||index===item.n_slices-1} onClick={()=>changeSlice(index+1)}>下一片</button></div></section>
   <aside className="editor-tools"><h2>{finished?"结果已保存":"调整轮廓"}</h2>{!finished&&<><p className="muted small">{medsam?"先框选，再微调。工具直接作用于左侧影像。":"用画笔补画，用橡皮去掉多余部分。"}</p><div className="drawing-tools">{([...(medsam?[["box","AI 框选"]]:[]),["brush","画笔"],["eraser","橡皮"],["pan","平移"]] as [Tool,string][]).map(([id,name])=><button key={id} disabled={busy} className={tool===id?"selected":""} onClick={()=>setTool(id)}>{name}</button>)}</div>
    {(tool==="brush"||tool==="eraser")&&<label className="field">笔刷大小 · {brush}<input type="range" min={1} max={12} value={brush} onChange={e=>setBrush(Number(e.target.value))}/></label>}<button className="btn" disabled={busy||!undo.current} onClick={()=>{if(undo.current){const old=mask?.slice()??null;setMask(undo.current.slice());undo.current=old;setVersion(v=>v+1);setDirty(true);}}}>撤销上一步</button></>}
    <label className="check"><input type="checkbox" checked={showMask} onChange={e=>setShowMask(e.target.checked)}/>显示我的轮廓</label>
    <details className="reference-details"><summary>需要对照时再打开</summary><button className="btn" disabled={busy} onClick={toggleReference}>{showReference?"隐藏数据集参考":"查看数据集参考"}</button><p className="small muted">{item.reference_note}</p></details>
    <div className="editor-footer-actions">{finished?<button className="btn btn-primary" disabled={busy} onClick={download}>下载标注文件</button>:<><button className="btn btn-primary" disabled={busy||!slice} onClick={finish}>完成这次标注</button><button className="btn" disabled={busy||!dirty} onClick={()=>void action(async()=>{await save();setNotice("草稿已保存，可以稍后继续。");})}>暂存草稿</button></>}<p className="small muted">{run.method==="medsam"?"只保存已处理切片。未处理区域不代表正常或无病变。":"请检查轮廓再完成。参考迁移结果可能不准确。"}</p></div>
    <details className="reference-details"><summary>需要助手帮忙？</summary><label className="field">描述你的操作问题<textarea value={question} maxLength={2000} onChange={e=>setQuestion(e.target.value)}/></label><button className="btn" disabled={busy||!question.trim()} onClick={()=>void action(async()=>{const result=await api.post<{reply:string}>("/api/admin/assistant/message",{assistant:localStorage.getItem("zsyy.assistant")??"local",message:question});setHelp(result.reply);})}>询问助手</button>{help&&<p className="small">{help}</p>}</details>
    <details className="reference-details"><summary>本次使用了什么</summary><p className="small">{run.method==="medsam"?"MedSAM ViT-B · 本机GPU推理 · 用户框提示":"灰度/HOG相似检索与标签迁移"}</p><p className="small muted">Bi-JROS 尚未完成接入。本工作台不提供诊断。</p></details>
   </aside></div>
 </div>;
}

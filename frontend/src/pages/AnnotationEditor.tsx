import { useEffect, useMemo, useRef, useState } from "react";
import { SliceViewer, type SliceViewerHandle, type Tool, type Overlay } from "../components/SliceViewer";
import { api, type SlicePayload } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import AnnotationAssistant from "../components/AnnotationAssistant";
import SliceNavigator from "../components/SliceNavigator";
import { defaultWL } from "../lib/render";

export interface AnnotationCase { id:string; dataset_id:string; dataset_name:string; target:string; plane:string; initial_slice:number; n_slices:number; shape:number[]; reference_note:string }
export interface AnnotationRun { id:string; case_id:string; method:string; status:string; error?:string; label_version_id?:number; reviewed_label_id?:number; resume_slice?:number }
interface ClassSlice {labels:string;height:number;width:number;revision:number}
interface LabelSlice extends SlicePayload { mask:string; dataset_gt_mask?:string }

export default function AnnotationEditor({item,run,medsam,onBack,onFinished}:{item:AnnotationCase;run:AnnotationRun;medsam:boolean;onBack:()=>void;onFinished:()=>void}) {
 const isBiJros=run.method==="bi_jros";
 const [labelId,setLabelId]=useState(run.reviewed_label_id??run.label_version_id!);
 const [finished,setFinished]=useState(!!run.reviewed_label_id);
 const [index,setIndex]=useState(run.resume_slice??item.initial_slice);
 const [slice,setSlice]=useState<LabelSlice|null>(null);
 const [mask,setMask]=useState<Uint8Array|null>(null);
 const [version,setVersion]=useState(0);
 const [tool,setTool]=useState<Tool>(isBiJros?"pan":medsam&&run.method==="medsam"?"box":"brush");
 const [selectedClass,setSelectedClass]=useState(11);
 const [classSlice,setClassSlice]=useState<ClassSlice|null>(null);
 const [brush,setBrush]=useState(3);
 const [box,setBox]=useState<number[]|null>(null);
 const [dirty,setDirty]=useState(false);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState(finished?"这次标注已完成，可以下载结果。":isBiJros?"Bi-JROS整例分割已完成。正在查看原始多类预测；选择类别后用画笔修正，其他类别会受到保护。":medsam?"在影像上拖出一个框，松手后我会帮你勾画这一片。":"已生成参考轮廓。需要时用画笔或橡皮修正。");
 const [,setHelp]=useState("");
 const [flow,setFlow]=useState<"idle"|"box"|"review"|"saved">("idle");
 const imageStage=useRef<HTMLElement>(null);const finishButton=useRef<HTMLButtonElement>(null);
 const [showMulti,setShowMulti]=useState(isBiJros);
 const [rawLabels,setRawLabels]=useState<string|null>(null);
 const [modelMetrics,setModelMetrics]=useState<{macro_dice:number;per_class_dice:Record<string,number|null>;note:string}|null>(null);
 const modelColors:Record<number,[number,number,number,number]>={1:[235,100,100,130],11:[110,190,240,130],22:[245,180,80,130],33:[110,220,140,130],44:[185,130,230,130],46:[240,130,200,150],47:[80,210,210,150],48:[230,220,90,150],49:[100,140,250,150],50:[240,155,100,150],51:[170,220,120,150],52:[185,160,235,150],55:[220,150,150,150]};
 useEffect(()=>{let alive=true;setRawLabels(null);if(showMulti&&isBiJros)api.get<{labels:string}>(`/api/admin/labels/${labelId}/bi-jros/slices/${index}`).then(r=>{if(alive)setRawLabels(r.labels);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[labelId,index,showMulti,isBiJros]);
 const [showReference,setShowReference]=useState(false);
 const [showMask,setShowMask]=useState(true);
 const undo=useRef<Uint8Array|null>(null);const viewer=useRef<SliceViewerHandle>(null);const guard=useRef(false);
 const [savedSlices,setSavedSlices]=useState<number[]>([]);
 const [displayWL,setDisplayWL]=useState<{window:number;level:number}|null>(null);
 const autoWL=useMemo(()=>slice?defaultWL(slice):{window:1,level:0},[slice]);const wl=displayWL??autoWL;
 useEffect(()=>{let alive=true;api.get<{saved_slices:number[]}>(`/api/admin/labels/${labelId}/coverage`).then(r=>{if(alive)setSavedSlices(r.saved_slices);}).catch(e=>{if(alive)setError(e.message);});return()=>{alive=false;};},[labelId]);
 useEffect(()=>{
  let alive=true;setSlice(null);setMask(null);setClassSlice(null);setBox(null);setFlow("idle");undo.current=null;setShowReference(false);
  Promise.all([api.get<LabelSlice>(`/api/admin/labels/${labelId}/slices/${index}`),isBiJros?api.get<ClassSlice>(`/api/admin/labels/${labelId}/classes/slices/${index}`):Promise.resolve(null)]).then(([s,c])=>{if(alive){setSlice(s);setClassSlice(c);setMask(c?b64ToBytes(c.labels).map(v=>v===selectedClass?1:0):b64ToBytes(s.mask));setVersion(v=>v+1);setDirty(false);}}).catch(e=>{if(alive)setError(e.message);});
  return()=>{alive=false;};
 },[labelId,index]);
 useEffect(()=>{
  const warn=(e:BeforeUnloadEvent)=>{if(dirty||busy){e.preventDefault();e.returnValue="";}};
  const nav=(e:MouseEvent)=>{if((dirty||busy)&&(e.target as HTMLElement).closest("a")){e.preventDefault();e.stopPropagation();setError("请先保存草稿，再离开当前标注。");}};
  window.addEventListener("beforeunload",warn);document.addEventListener("click",nav,true);
  return()=>{window.removeEventListener("beforeunload",warn);document.removeEventListener("click",nav,true);};
 },[dirty,busy]);
 const save=async(value=mask)=>{if(!value||!slice)return;if(isBiJros){if(!classSlice)throw new Error("类别数据尚未加载");const result=await api.put<ClassSlice & {protected_pixels:number}>(`/api/admin/labels/${labelId}/classes/slices/${index}`,{height:slice.height,width:slice.width,mask:bytesToB64(value),label_value:selectedClass,revision:classSlice.revision});setClassSlice(result);setMask(b64ToBytes(result.labels).map(v=>v===selectedClass?1:0));setVersion(v=>v+1);}else await api.put(`/api/admin/labels/${labelId}/slices/${index}`,{height:slice.height,width:slice.width,mask:bytesToB64(value)});setSavedSlices(old=>old.includes(index)?old:[...old,index]);setDirty(false);};
 const action=async(fn:()=>Promise<unknown>)=>{if(guard.current)return;guard.current=true;setBusy(true);setError("");try{await fn();}catch(e){setError((e as Error).message);setNotice("操作没有完成，请查看提示后重试。已有草稿仍保留。");setHelp("操作未完成："+(e as Error).message);}finally{guard.current=false;setBusy(false);}};
 const changeSlice=(next:number)=>{if(next<0||next>=item.n_slices||next===index)return;void action(async()=>{if(dirty)await save();setIndex(next);});};
 const segment=(selection:number[])=>void action(async()=>{
  if(dirty)await save();setNotice("正在分析你框选的区域，通常需要几秒…");
  const output=await api.post<{mask:string;elapsed_s:number;foreground_pixels:number}>(`/api/admin/labels/${labelId}/slices/${index}/medsam`,{box:selection});
  undo.current=mask?.slice()??null;const predicted=b64ToBytes(output.mask);setMask(predicted);setVersion(v=>v+1);setDirty(true);await save(predicted);
  setTool(output.foreground_pixels?"brush":"box");setBox(null);setFlow(output.foreground_pixels?"review":"box");
  setHelp(output.foreground_pixels?"轮廓已生成并存为草稿，已切换画笔。请检查轮廓，直接修正后说‘保存草稿’。":"未找到前景，请重新框选，或切换画笔手动勾画。");
  setNotice(output.foreground_pixels?`MedSAM 已完成勾画（模型用时 ${output.elapsed_s} 秒）。轮廓已存为草稿，可以用画笔修正。`:"模型没有找到前景。试着重新框选，或改用画笔。");
 });
 const finish=()=>void action(async()=>{if(dirty)await save();const result=await api.post<{id:number}>(`/api/admin/labels/${labelId}/approve`,{note:"用户在引导工作台确认；仅对已处理切片负责。"});setFinished(true);setLabelId(result.id);setNotice("标注已完成。下载文件，或返回选择下一例。");onFinished();});
 const downloadFile=async()=>{if(dirty)await save();const r=await fetch(`/api/admin/labels/${labelId}/export`,{headers:{"X-Demo-Role":"teacher"}});if(!r.ok){const d=await r.json();throw new Error(d.detail??"下载失败");}const url=URL.createObjectURL(await r.blob());const a=document.createElement("a");a.href=url;a.download=`${item.id}_annotation.zip`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
 const download=()=>void action(downloadFile);
 const toggleReference=()=>void action(async()=>{if(showReference){setShowReference(false);return;}const r=await api.get<LabelSlice>(`/api/admin/labels/${labelId}/slices/${index}?include_gt=true`);setSlice(s=>s?{...s,dataset_gt_mask:r.dataset_gt_mask}:s);setShowReference(true);});
 const focusImage=()=>{imageStage.current?.scrollIntoView({behavior:"smooth",block:"center"});};
 const chooseClass=async(value:number)=>{
  if(!isBiJros||!modelColors[value])throw new Error("该类别不可用");
  if(dirty)await save();
  const c=await api.get<ClassSlice>(`/api/admin/labels/${labelId}/classes/slices/${index}`);
  setClassSlice(c);setSelectedClass(value);setMask(b64ToBytes(c.labels).map(v=>v===value?1:0));setVersion(v=>v+1);undo.current=null;setShowMulti(false);setTool("brush");setFlow("review");setNotice(`正在修正标签 ${value}，其他类别受到保护。`);
 };
 const performCommand=async(command:string,args:Record<string,number>={}):Promise<string>=>{
  if(command==="download"){if(!finished)throw new Error("请先人工确认完成，再下载结果");await downloadFile();return "标注文件已生成，下载已发起。";}
  if(finished)throw new Error("这次标注已经完成。请返回影像列表新建标注，或下载现有结果。");
  if(!slice||!mask)throw new Error("影像正在加载，请稍后再试。");
  if(command==="select_class"){await chooseClass(args.label_value);return `已选择标签 ${args.label_value}，直接在影像上修正。`;
  }else if(command==="next_slice"||command==="previous_slice"){
   const next=index+(command==="next_slice"?1:-1);if(next<0||next>=item.n_slices)throw new Error("已到第一片或最后一片");if(dirty)await save();setIndex(next);return `已保存修改，正在打开第 ${next+1} 片。`;
  }else if(command==="select_box"){
   if(!medsam)throw new Error("MedSAM尚未配置，暂时无法自动分割。可以用画笔手动标注。");
   setShowMulti(false);setTool("box");setBox(null);setShowMask(true);setFlow("box");
   const text="已切换到 AI 框选。请在影像上拖框圈住目标，松手后自动分割；不需要再点击执行。";
   setHelp(text);setNotice(text);focusImage();return text;
  }else if(command==="select_brush"||command==="select_eraser"){
   setShowMulti(false);setTool(command==="select_brush"?"brush":"eraser");setShowMask(true);setFlow("review");
   const text=command==="select_brush"?"已切换画笔，直接在影像上补画轮廓。修改后说‘保存草稿’。":"已切换橡皮，直接擦除多余轮廓。修改后说‘保存草稿’。";
   setHelp(text);setNotice(text);focusImage();return text;
  }else if(command==="save_draft"){
   if(!dirty){setHelp("当前没有未保存的修改。请先框选或修正轮廓；已有草稿仍保留。");return "当前修改已保存，无需重复保存。";}
   await save();setFlow("saved");setHelp("修改已保存为草稿。确认轮廓无误后，点击‘完成这次标注’生成最终版本。");setNotice("修改已保存。可以继续下一片，也可以完成这次标注。");return "修改已保存为草稿。可以继续下一片，或检查后完成标注。";
  }else if(command==="review_finish"){
   setHelp("请检查轮廓，再点击‘完成这次标注’确认。未保存的修改会一起保存。");setNotice("最后一步：检查轮廓后，点击‘完成这次标注’。");finishButton.current?.scrollIntoView({behavior:"smooth",block:"center"});finishButton.current?.focus({preventScroll:true});return "已定位到完成按钮。请检查轮廓并亲自点击确认，助手不会代替你审核。";
  }else throw new Error("助手返回了不支持的操作，尚未执行。");
 };
 const executeTool=async(name:string,args:Record<string,number>)=>{
  if(guard.current)throw new Error("正在执行另一项操作，请稍候");guard.current=true;setBusy(true);setError("");
  try{return await performCommand(name,args);}catch(e){setError((e as Error).message);throw e;}finally{guard.current=false;setBusy(false);}
 };
 const overlays:Overlay[]=[];
 if(isBiJros&&!showMulti&&classSlice&&showMask)overlays.push({labels:b64ToBytes(classSlice.labels).map(v=>v===selectedClass?0:v),palette:modelColors});
 if(showMulti&&rawLabels)overlays.push({labels:b64ToBytes(rawLabels),palette:modelColors});
 if(showReference&&slice?.dataset_gt_mask)overlays.push({labels:b64ToBytes(slice.dataset_gt_mask),palette:{},contour:[{value:1,color:"#f0d38c"}]});
 return <div className="guided-editor">
  <div className="editor-heading"><button className="btn" disabled={busy} onClick={()=>void action(async()=>{if(dirty)await save();onBack();})}>← 返回影像列表</button><div><h1>{item.dataset_id==="oasis_local"?"OASIS 全脑影像":"海马影像"}</h1><p>{item.id} · {finished?"已完成":"标注中"}</p></div><span className="editor-state">{busy?"处理中":dirty?"有修改 · 完成时自动保存":"草稿已保留"}</span></div>
  <div className="guide-message" role="status"><span className="assistant-avatar">溯</span><div><strong>标注助手</strong><p>{busy?"正在处理，请稍候。":notice}</p>{isBiJros&&!finished&&flow==="idle"&&<button className="btn" disabled={busy||!slice} onClick={()=>void action(()=>chooseClass(selectedClass))}>开始逐类修正 →</button>}{!finished&&flow!=="idle"&&<div className="assistant-next-actions"><span className="small">{flow==="box"?"1 框选目标 → 2 自动勾画 → 3 修正保存":flow==="review"?"轮廓已就绪 · 检查并修正":"草稿已保存 · 可继续或完成"}</span>{flow!=="box"&&<button className="btn" disabled={busy} onClick={()=>void action(()=>performCommand(dirty?"save_draft":"select_brush"))}>{dirty?"保存修改":"修正轮廓"}</button>}<button className="btn" disabled={busy} onClick={()=>void action(()=>performCommand("select_box"))}>{flow==="box"?"定位到影像":"重新框选"}</button></div>}</div></div>
  {error&&<div className="guide-error" role="alert">{error}</div>}
  <div className="guided-edit-grid"><section ref={imageStage} className="image-stage"><div className="image-stage-top"><span>{item.plane==="coronal"?"冠状面":"矢状面"} · 第 {index+1} / {item.n_slices} 片</span><button onClick={()=>viewer.current?.fit()}>适应窗口</button></div>
   <SliceViewer ref={viewer} image={slice} wl={wl} mask={mask} maskVersion={version} showMask={showMask&&!showMulti} editable={!busy&&!finished&&!showMulti} tool={tool} brushSize={brush} box={box} onBoxChange={setBox} onBoxComplete={segment}
    onStrokeStart={()=>{undo.current=mask?.slice()??null;}} onStrokeCancel={()=>{if(undo.current){setMask(undo.current.slice());setVersion(v=>v+1);}}}
    onStrokeEnd={changed=>{if(changed){if(isBiJros&&classSlice&&mask){const labels=b64ToBytes(classSlice.labels);for(let i=0;i<mask.length;i++)if(labels[i]!==0&&labels[i]!==selectedClass)mask[i]=0;}setFlow("review");setDirty(true);setVersion(v=>v+1);}}} orientation={slice?.orientation} overlays={overlays} className="guided-viewer" maskFill={isBiJros?modelColors[selectedClass]:undefined} maskLine={isBiJros?`rgb(${modelColors[selectedClass].slice(0,3).join(",")})`:undefined} label={showMulti?"Bi-JROS 原始多类预测 · 只读查看":finished?"已确认轮廓":tool==="box"?"拖出矩形框，松手开始AI勾画":"直接在影像上修正轮廓"}/>
   <div className="slice-navigation"><button disabled={busy||!slice||index===0} onClick={()=>changeSlice(index-1)}>上一片</button><input aria-label="切片位置" type="range" min={0} max={item.n_slices-1} value={index} disabled={busy||!slice} onChange={e=>changeSlice(Number(e.target.value))}/><button disabled={busy||!slice||index===item.n_slices-1} onClick={()=>changeSlice(index+1)}>下一片</button></div><SliceNavigator caseId={item.id} total={item.n_slices} index={index} onSelect={changeSlice} disabled={busy||!slice} saved={savedSlices}/></section>
   <aside className="editor-tools"><h2>{finished?"结果已保存":"调整轮廓"}</h2>{!finished&&<>{isBiJros&&<label className="field">修正类别<select aria-label="修正类别" disabled={busy||!classSlice} value={selectedClass} onChange={e=>void action(()=>chooseClass(Number(e.target.value)))}>{Object.keys(modelColors).map(v=><option key={v} value={v}>标签 {v}</option>)}</select><span className="small">只修改选中类别，不覆盖其他类别。调整类别交界时，先擦除原类别，再切换类别补画。</span></label>}<p className="muted small">{isBiJros?"选择类别，再用画笔补画、橡皮擦除。":medsam?"先框选，再微调。工具直接作用于左侧影像。":"用画笔补画，用橡皮去掉多余部分。"}</p><div className="drawing-tools">{([...(medsam&&!isBiJros?[["box","AI 框选"]]:[]),["brush","画笔"],["eraser","橡皮"],["pan","平移"]] as [Tool,string][]).map(([id,name])=><button key={id} disabled={busy} className={tool===id?"selected":""} onClick={()=>{setTool(id);if(id!=="pan")setShowMulti(false);}}>{name}</button>)}</div>
    {(tool==="brush"||tool==="eraser")&&<label className="field">笔刷大小 · {brush}<input type="range" min={1} max={12} value={brush} onChange={e=>setBrush(Number(e.target.value))}/></label>}<button className="btn" disabled={busy||!undo.current} onClick={()=>{if(undo.current){const old=mask?.slice()??null;setMask(undo.current.slice());undo.current=old;setVersion(v=>v+1);setDirty(true);}}}>撤销上一步</button></>}
    <AnnotationAssistant context={{stage:"edit",method:run.method,finished,selected_class:selectedClass,slice_index:index,dirty}} execute={executeTool} disabled={busy||!slice}/>
    {isBiJros&&<section className="reference-details"><label className="check"><input type="checkbox" checked={showMulti} onChange={e=>{setShowMulti(e.target.checked);if(e.target.checked)setTool("pan");}}/>查看 Bi-JROS 原始多类预测</label><p>原始预测只读。关闭后查看并修正当前类别，下载包含修正后的多类别文件。类别解剖名称待核实。</p>{showMulti&&<div className="model-legend">{Object.entries(modelColors).map(([id,c])=><span key={id}><i style={{background:`rgb(${c[0]},${c[1]},${c[2]})`}}/>标签 {id}</span>)}</div>}<button className="btn" disabled={busy} onClick={()=>void action(async()=>{setModelMetrics(await api.get(`/api/admin/labels/${labelId}/bi-jros/evaluation`));})}>评估原始多类预测</button>{modelMetrics&&<div data-testid="bijros-metrics"><p>13类平均 Dice：{modelMetrics.macro_dice.toFixed(4)}</p><p>{modelMetrics.note}</p><details><summary>各标签 Dice</summary>{Object.entries(modelMetrics.per_class_dice).map(([id,d])=><p key={id}>标签 {id}：{d?.toFixed(4)??"双方缺失"}</p>)}</details></div>}</section>}
    <details className="reference-details"><summary>影像显示 · 窗宽窗位与缩放</summary><label className="field">窗宽 {wl.window.toFixed(0)}<input aria-label="窗宽" type="range" min={1} max={Math.max(2,(slice?.vmax??1000)-(slice?.vmin??0))} value={wl.window} onChange={e=>setDisplayWL({...wl,window:Number(e.target.value)})}/></label><label className="field">窗位 {wl.level.toFixed(0)}<input aria-label="窗位" type="range" min={slice?.vmin??0} max={slice?.vmax??1000} value={wl.level} onChange={e=>setDisplayWL({...wl,level:Number(e.target.value)})}/></label><button className="btn" onClick={()=>setDisplayWL(null)}>重置窗宽窗位</button><button className="btn" onClick={()=>viewer.current?.zoomBy(1.25)}>放大</button><button className="btn" onClick={()=>viewer.current?.zoomBy(.8)}>缩小</button></details>
    <label className="check"><input type="checkbox" checked={showMask} onChange={e=>setShowMask(e.target.checked)}/>显示我的轮廓</label>
    <details className="reference-details"><summary>需要对照时再打开</summary><button className="btn" disabled={busy} onClick={toggleReference}>{showReference?"隐藏数据集参考":"查看数据集参考"}</button><p className="small muted">{item.reference_note}</p></details>
    <div className="editor-footer-actions">{finished?<button className="btn btn-primary" disabled={busy} onClick={download}>下载标注文件</button>:<><button ref={finishButton} className="btn btn-primary" disabled={busy||!slice} onClick={finish}>完成这次标注</button><button className="btn" disabled={busy||!dirty} onClick={()=>void action(async()=>{await save();setNotice("草稿已保存，可以稍后继续。");})}>暂存草稿</button></>}<p className="small muted">{run.method==="medsam"?"只保存已处理切片。未处理区域不代表正常或无病变。":isBiJros?"逐类修正会单独保存；原始预测仍保留。未修改切片仍是模型候选，需要人工检查。":"请检查轮廓再完成。参考迁移结果可能不准确。"}</p></div>
    <details className="reference-details"><summary>本次使用了什么</summary><p className="small">{isBiJros?"Bi-JROS 编码器 + 分割解码器 · 本机整例推理；未运行配准分支":run.method==="medsam"?"MedSAM ViT-B · 本机GPU推理 · 用户框提示":"灰度/HOG相似检索与标签迁移"}</p><p className="small muted">Bi-JROS为实验性接入，权重训练数据范围待核实。本工作台不提供诊断。</p></details>
   </aside></div>
 </div>;
}

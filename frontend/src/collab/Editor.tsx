import { useCallback, useEffect, useRef, useState } from "react";
import type { Assignment, Box, Location, Note, Patch, Region } from "../../../contracts/collab/v1/contracts";
import { useFrame } from "../components/ImagingFrame";
import { api as platform, ApiError, newRequestId, workspaceFetch } from "../lib/api";
import { patch, planes, type FrameQuery, type SliceKey, type HistoryItem } from "../lib/imaging";
import type { PlaneIndices } from "../lib/linkedSlices";
import { EditorSelectors, EditSlice, type Neighbor, type TeamSlice } from "../pages/ImagingEditor";
import { ApiFailure, demo, guard } from "./client";
import { useWrite, type Workspace } from "./shared";
import "./Editor.css";

const stageNames:Record<Assignment["snapshots"][number]["stage"],string>={
  initial:"初稿",student:"学生提交",reviewer:"研究生送审",doctor:"医生终审",return:"医生退回",dispute:"争议复核"
};

function patchFor(diff:Uint8Array,width:number,value:number):Patch|undefined {
  const p=patch(diff,width,value);
  return p?{bbox:p.bbox as Box,mask:p.mask}:undefined;
}
function useActiveTime(){
  const seconds=useRef(0);
  useEffect(()=>{
    let last=Date.now();
    const resume=()=>{last=Date.now();};
    const timer=setInterval(()=>{if(!document.hidden&&Date.now()-last<60000)seconds.current++;},1000);
    const events=["pointerdown","keydown","wheel","visibilitychange"];
    events.forEach(e=>document.addEventListener(e,resume));
    return ()=>{clearInterval(timer);events.forEach(e=>document.removeEventListener(e,resume));};
  },[]);
  return seconds;
}

// The protocol mock indexes the display array directly. The native reader reverses
// both display axes relative to the fixed slice indices of its RAS volume.
function focusIndices(r:Region,w:number,h:number):PlaneIndices {
  const [x0,y0,x1,y1]=r.box;
  const col=Math.floor((x0+x1)/2),row=Math.floor((y0+y1)/2);
  const x=demo?col:w-1-col,y=demo?row:h-1-row;
  if(r.plane==="coronal")return {sagittal:x,axial:y,coronal:r.slice_index};
  if(r.plane==="sagittal")return {coronal:x,axial:y,sagittal:r.slice_index};
  return {sagittal:x,coronal:y,axial:r.slice_index};
}

function handoffNotes(a:Assignment,user:Workspace["user"]){
  const questions=a.notes.filter(n=>n.kind==="question"&&n.author_id===a.student_id);
  const returns=a.notes.filter(n=>n.kind==="return"&&n.author_id===a.doctor_id).reverse();
  const lastSnapshot=a.snapshots[a.snapshots.length-1];
  // Start each round at the requested location, then resume the owner's own edits.
  const resumeOwnEdits=user.user_id===a.owner_id&&lastSnapshot&&a.version&&a.version.revision>lastSnapshot.version.revision;
  const firstNote=user.role==="student"||resumeOwnEdits?undefined:returns[0]??questions[0];
  return {questions,returns,lastSnapshot,firstNote};
}

export default function Editor({a,update,user,api,projects,datasets,setGuard,integrated}:Workspace&{
  a:Assignment;update:(next:Assignment)=>void;
}){
  const id=a.assignment_id;
  const version=a.version!;
  const project=projects.find(p=>p.project_id===a.project_id);
  const ds=datasets.find(d=>d.task_id===a.task_id&&d.dataset_id===project?.dataset_id);
  const labels=Object.entries(ds?.labels??{}).filter(([v])=>Number(v)>0);
  const path=integrated?"/api/platform/v1/assignments/"+encodeURIComponent(id):undefined;
  const [history,setHistory]=useState<number>();
  const [neighbor,setNeighbor]=useState<Neighbor|null>(null);
  const [edits,setEdits]=useState<HistoryItem[]>([]);
  const [historyError,historyFailed]=useState("");
  useEffect(()=>{
    setEdits([]);historyFailed("");
    if(!path)return;
    const abort=new AbortController();
    platform.get<{history:HistoryItem[]}>(path+"/history",abort.signal)
      .then(r=>{if(!abort.signal.aborted)setEdits(r.history);})
      .catch(e=>{if(!abort.signal.aborted)historyFailed(e.message);});
    return ()=>abort.abort();
  },[path,version.revision,a.state]);
  const revision=history??version.revision;
  const current=revision===version.revision;
  const mine=user.user_id===a.owner_id && (
    (user.role==="student"&&a.state==="annotating"&&user.user_id===a.student_id)||
    (user.role==="reviewer"&&a.state==="in_review"&&user.user_id===a.reviewer_id)||
    (user.role==="doctor"&&a.state==="in_final"&&user.user_id===a.doctor_id));
  const editable=mine&&current&&a.can_edit;
  const signoff=user.role==="reviewer"&&a.allowed_actions.includes("send_doctor")?"send_doctor":
    user.role==="doctor"&&a.allowed_actions.includes("finalize")?"finalize":null;
  const canReturn=mine&&current&&user.role==="doctor"&&a.allowed_actions.includes("return_reviewer");
  const canSubmit=mine&&current&&(!!signoff||(user.role==="student"&&a.allowed_actions.includes("submit")));
  const reviewLabel=signoff==="send_doctor"?"提交医生终审":"确认终审通过";
  const {questions,returns,lastSnapshot,firstNote}=handoffNotes(a,user);
  const stageStart=lastSnapshot?.version.revision??version.revision;
  const start=firstNote?.location??a.resume;
  const [plane,selectPlane]=useState<Location["plane"]>(start?.plane??"axial");
  const [indices,setIndices]=useState<PlaneIndices>(()=>start?{[start.plane]:start.slice_index}:{});
  const [label,setLabel]=useState(start?.label_value??Number(labels[0]?.[0]));
  const [all,setAll]=useState(false);
  const [direct,setDirect]=useState(true);
  const [dirty,setDirty]=useState(false);
  const [saving,setSaving]=useState(false);
  const [composing,compose]=useState<"question"|"return"|null>(null);
  const [box,setBox]=useState<Box>();
  const [draft,setDraft]=useState("");
  const [focus,highlight]=useState<Note|undefined>(firstNote);
  const [focusVisit,setFocusVisit]=useState(0);
  const [conflict,stale]=useState(false);
  const [notice,notify]=useState("");
  const [reload,refresh]=useState(0);
  const [confirming,confirm]=useState(false);
  const dialog=useRef<HTMLDialogElement>(null);
  const activeTime=useActiveTime();
  const write=useWrite();
  const loader=useCallback((q:FrameQuery,signal?:AbortSignal)=>api.frame(id,q,signal),[id,api]);
  const query:FrameQuery={case_id:a.case_id,task_id:a.task_id,plane,slice_index:indices[plane],
    label_value:label,label_version_id:version.label_version_id,view_revision:revision,include_labels:true};
  const {shown,frame,error}=useFrame(labels.length?query:null,reload,indices,loader);
  const locked=write.busy||saving||conflict||confirming;
  const canChange=!locked&&!dirty&&!composing;
  const canRestore=!!path&&mine&&a.can_edit&&!current&&revision>=stageStart;
  const hasDraft=!!box||!!draft.trim()||dirty;
  const showFocus=focus&&focus.location.plane===shown?.query.plane &&
    focus.location.slice_index===shown.frame.slice_index&&focus.location.label_value===shown.query.label_value;
  useEffect(()=>{
    setGuard(hasDraft||write.busy||saving);
    return ()=>setGuard(false);
  },[setGuard,hasDraft,write.busy,saving]);
  useEffect(()=>{
    if(confirming)dialog.current?.showModal();
    else dialog.current?.close();
  },[confirming]);
  const pendingJump=useRef<Note|undefined>(firstNote);
  useEffect(()=>{
    const note=pendingJump.current;
    if(!note||!frame||plane!==note.location.plane||frame.slice_index!==note.location.slice_index)return;
    pendingJump.current=undefined;
    setIndices(focusIndices(note.location,frame.width,frame.height));
  },[frame,plane,focus]);
  function locate(note:Note){
    if(!canChange)return;
    // A discarded Agent preview keeps its local box, even on the same slice.
    // Reset the view on explicit jumps so that the note's box takes priority.
    setFocusVisit(n=>n+1);
    pendingJump.current=note;setNeighbor(null);
    const r=note.location;
    selectPlane(r.plane);setIndices({[r.plane]:r.slice_index});setLabel(r.label_value);setAll(false);
    highlight(note);notify("");write.clear();
    if(frame&&plane===r.plane){
      pendingJump.current=undefined;setIndices(focusIndices(r,frame.width,frame.height));
    }
  }
  function move(p:Location["plane"],i:number){
    if(!canChange)return;
    pendingJump.current=undefined;
    setIndices(previous=>({...previous,[p]:i}));notify("");write.clear();
  }
  function navigate(next:SliceKey,proposal?:Neighbor|null){
    if(!canChange)return;
    setNeighbor(proposal??null);
    selectPlane(next.plane as Location["plane"]);setLabel(next.label_value);
    if(next.slice_index!=null)move(next.plane as Location["plane"],next.slice_index);
    highlight(undefined);
  }
  function beginNote(kind:"question"|"return"){
    if(!canChange||!frame||all)return;
    compose(kind);setNeighbor(null);notify("");write.clear();
  }
  function clearDraft(){compose(null);setBox(undefined);setDraft("");}
  const accept:TeamSlice["accept"]=async(previewId,regionIds,requestId,patches)=>{
    if(!path||!editable||!frame||locked||composing||frame.revision!==version.revision)
      throw Error("当前修订暂不可接受预览。");
    try{
      const next=await platform.post<Assignment>(path+"/previews/accept",{
        ...guard(a),preview_id:previewId,region_ids:regionIds,request_id:requestId,
        manual_add:patches.manual_add??undefined,manual_remove:patches.manual_remove??undefined
      });
      update(next);setNeighbor(null);notify("");write.clear();
    }catch(e){
      if(e instanceof ApiError&&e.status===403)stale(true);
      throw e;
    }
  };
  async function save(diff:Uint8Array){
    if(!editable||!frame||locked||composing||frame.revision!==version.revision)throw Error("当前修订暂不可写。");
    try{
      const next=await api.edit(id,{...guard(a),plane,label_value:label,slice_index:frame.slice_index,
        manual_add:patchFor(diff,frame.width,1),manual_remove:patchFor(diff,frame.width,2)});
      update(next);notify("");write.clear();
    }catch(e){
      if(e instanceof ApiFailure && [403,409].includes(e.status)){
        stale(true);throw new ApiError(e.status,"工作单已变化，本次未保存。");
      }
      throw e;
    }
  }
  function change(action:"note"|"return"|"submit"){
    if(!mine||!current||!frame||frame.revision!==version.revision||write.busy||saving||conflict||dirty)return;
    void write.run(async()=>{
      try{
        if(action==="note"&&composing==="question"&&box&&draft.trim()&&user.role==="student"){
          const next=await api.note(id,{...guard(a),kind:"question",body:draft.trim(),
            location:{plane,label_value:label,slice_index:frame.slice_index,box}});
          update(next);clearDraft();
          highlight(next.notes.find(n=>!a.notes.some(prev=>prev.note_id===n.note_id)));
          notify("已记录，提交时将随标注一起送给研究生。");
        }else if(action==="return"&&composing==="return"&&canReturn&&draft.trim()){
          const next=await api.submit(id,{...guard(a),action:"return_reviewer",reason:draft.trim(),
            location:{plane,label_value:label,slice_index:frame.slice_index,box:box??[0,0,frame.width,frame.height]},
            active_seconds:activeTime.current});
          update(next);clearDraft();setNeighbor(null);setDirect(true);
          highlight(next.notes.find(n=>n.kind==="return"&&!a.notes.some(prev=>prev.note_id===n.note_id)));
          notify("已将 r"+version.revision+" 和退回意见交给 "+a.reviewer_id+"，等待重新送审。");
        }else if(action==="submit"&&!composing&&canSubmit){
          const next=await api.submit(id,{...guard(a),action:signoff??"submit",active_seconds:activeTime.current});
          update(next);setNeighbor(null);setDirect(true);
          notify(signoff==="finalize"?"终审稿 r"+version.revision+" 已锁定。":
            "已将 r"+version.revision+" 交给 "+(signoff?a.doctor_id:a.reviewer_id)+"。");
        }
      }catch(e){
        if(e instanceof ApiFailure&&(e.status===409||e.status===403))stale(true);
        throw e;
      }finally{confirm(false);}
    });
  }
  function download(){
    void write.run(async()=>{
      const result=await workspaceFetch("/api/platform/v1/assignments/"+encodeURIComponent(id)+"/export");
      if(!result.ok)throw Error("当前终审稿无法导出，请刷新确认版本和权限。");
      const url=URL.createObjectURL(await result.blob());
      const anchor=document.createElement("a");
      anchor.href=url;anchor.download="approved-"+id+"-r"+version.revision+".zip";anchor.click();
      window.setTimeout(()=>URL.revokeObjectURL(url),30000);
    });
  }
  function reloadAssignment(){
    if(write.busy||saving||confirming)return;
    if(hasDraft&&!window.confirm("刷新会放弃当前未保存的内容，确定继续吗？"))return;
    void write.run(async()=>{
      const latest=await api.detail(id);
      const {firstNote:note,lastSnapshot:snapshot}=handoffNotes(latest,user);
      if(snapshot?.snapshot_id!==lastSnapshot?.snapshot_id){
        activeTime.current=0;
        const target=note?.location??latest.resume;
        pendingJump.current=note;highlight(note);
        selectPlane(target?.plane??"axial");setIndices(target?{[target.plane]:target.slice_index}:{});
        setLabel(target?.label_value??Number(labels[0]?.[0]));setAll(false);
      }
      clearDraft();setNeighbor(null);setDirect(true);notify("");update(latest);
      stale(false);setHistory(undefined);refresh(r=>r+1);
    });
  }
  if(!labels.length||!ds)return <p role="alert">未读取到项目标签，请返回任务重新登录。</p>;
  const status=user.role==="student"?(editable?"初学者标注":"已提交给研究生"):
    a.state==="finalized"?"终审已通过":
    user.role==="doctor"?(a.state!=="in_final"?"已退回给研究生":editable?"医生终审":"待终审稿"):
    a.state==="in_final"?"已提交给医生":editable?(lastSnapshot?.stage==="return"?"按医生意见返修":"高级标注者（研究生）精修"):"学生提交稿";
  const source=editable&&frame?edits.find(row=>row.propagatable&&row.plane===plane&&row.label_value===label&&
    row.slice_index===frame.slice_index&&row.revision<=revision):undefined;
  const lastSource=source?.box&&source.intent&&source.edit_id?{
    id:source.edit_id,box:source.box,intent:source.intent,index:source.slice_index,plane:source.plane,label
  }:null;
  function restore(){
    if(!canRestore||!canChange||!frame)return;
    if(!window.confirm("确认将整例恢复到 r"+revision+"？会新增一条修订，保留当前版本。"))return;
    void write.run(async()=>{
      const next=await platform.post<Assignment>(path+"/restore",{...guard(a),plane,slice_index:frame.slice_index,
        label_value:label,revision,request_id:newRequestId()});
      update(next);setHistory(undefined);setNeighbor(null);notify("已恢复历史修订。");
    });
  }
  const versions=<section className="panel imaging-history team-revisions">
    <label className="field">查看修订
      <select disabled={!canChange} value={revision} onChange={e=>{setNeighbor(null);setHistory(+e.target.value===version.revision?undefined:+e.target.value);}}>
        {Array.from({length:version.revision+1},(_,i)=>version.revision-i).map(r=><option key={r} value={r}>
          r{r}{r===version.revision?" · 当前":""}
          {a.snapshots.filter(s=>s.version.revision===r).map(s=>" · "+stageNames[s.stage]).join("")}
        </option>)}
      </select>
    </label>
    {!current&&<button className="btn" onClick={()=>setHistory(undefined)}>回到最新修订</button>}
    {canRestore&&<button className="btn" disabled={!canChange||!frame} onClick={restore}>整例恢复到此修订</button>}
    {historyError&&<p role="alert">{historyError}</p>}
  </section>;
  const noteButton=(n:Note,i:number)=>{
    const feedback=n.kind==="return";
    const active=!!showFocus&&focus.note_id===n.note_id;
    return <button key={n.note_id} className="btn co-note" aria-label={(feedback?"定位医生意见 ":"定位疑问 ")+(i+1)}
      disabled={!canChange} aria-pressed={active} onClick={()=>locate(n)}>
      <small>{planes[n.location.plane]}第 {n.location.slice_index+1} 片 · {ds.labels[n.location.label_value]} · {feedback?"退回时":"提问时"} r{n.version.revision}</small>
      <span>{n.body}</span><small>{active?"已定位":"定位原框 ↗"}</small>
    </button>;
  };
  const controls=<section className="imaging-control-section team-handoff">
    {composing==="return"?<>
      <h3>退回修改</h3>
      <div className="co-ask">
        <label className="field">退回意见
          <textarea rows={3} value={draft} disabled={locked} required placeholder="请说明需要复查或修改的位置和原因"
            onChange={e=>setDraft(e.target.value)}/>
        </label>
        <p>{planes[plane]}第 {(frame?.slice_index??0)+1} 片 · {ds.labels[label]} · {box?"已框选区域":"整张切片"}</p>
        {box?<button className="btn" disabled={locked} onClick={()=>setBox(undefined)}>改为整张切片</button>:
          <p className="small">可在主图拖框，指定需要返修的区域。</p>}
        <p className="small">退回后，由 {a.reviewer_id} 在 r{version.revision} 上修改并重新送审。</p>
        <div className="imaging-actions">
          <button className="btn" disabled={locked} onClick={clearDraft}>取消退回</button>
          <button className="btn btn-primary" disabled={!canReturn||!draft.trim()||locked||dirty||!frame}
            onClick={()=>change("return")}>确认退回</button>
        </div>
      </div>
    </>:<>
    {returns.length>0&&<>
      <h3>医生意见 · {returns.length} 条</h3>
      {noteButton(returns[0],0)}
      {returns.length>1&&<details className="team-earlier-returns">
        <summary>此前的退回意见（{returns.length-1}）</summary>
        {returns.slice(1).map((n,i)=>noteButton(n,i+1))}
      </details>}
    </>}
    <h3>{user.role==="student"?"我的疑问":"学生疑问"} · {questions.length}</h3>
    {editable&&user.role==="student"&&(!composing?
      <button className="btn" disabled={all||!canChange||!frame} onClick={()=>beginNote("question")}>框选提问</button>:
      <div className="co-ask">
        <p>{box?"已选中 "+planes[plane]+"第 "+((frame?.slice_index??0)+1)+" 片，可重新框选。":"在主图上拖出矩形框，标记希望研究生查看的位置。"}</p>
        {box&&<label className="field">疑问内容<textarea rows={3} value={draft} disabled={locked} placeholder="描述你不确定的边界或结构" onChange={e=>setDraft(e.target.value)}/></label>}
        <div className="imaging-actions"><button className="btn" disabled={locked} onClick={clearDraft}>取消提问</button>
        {box&&<button className="btn btn-primary" disabled={!draft.trim()||locked} onClick={()=>change("note")}>记录疑问</button>}</div>
      </div>)}
    {!questions.length&&<p className="small">{user.role==="student"?"疑问会随整例提交，可不填。":"本次提交未附疑问。"}</p>}
    {questions.map(noteButton)}
    {notice&&<p className="small" role="status">{notice}</p>}
    {integrated&&user.role==="doctor"&&a.state==="finalized"&&
      <button disabled={write.busy||!current} className="btn btn-primary" onClick={download}>导出终审标注</button>}
    {(canSubmit||canReturn)&&<>
      {canReturn&&<p className="small">{all?"请先选择具体的修正类别，再退回修改。":"可直接通过送审稿、修改后通过，或写意见退回研究生。"}</p>}
      {signoff==="send_doctor"&&lastSnapshot?.stage==="student"&&stageStart===revision&&!dirty&&<p className="small">认可学生稿时，可直接提交医生终审。</p>}
      {signoff==="send_doctor"&&lastSnapshot?.stage==="return"&&<p className="small">核对医生意见后，保存修改并重新送审。</p>}
      {dirty&&!saving&&<p className="small" role="status">请先保存修改或处理当前预览，再交接。</p>}
      <div className="imaging-actions team-review-actions">
        {canReturn&&<button className="btn" disabled={!canChange||!frame||all} onClick={()=>beginNote("return")}>退回修改</button>}
        {canSubmit&&<button className="btn btn-primary" disabled={!canChange||!frame}
          onClick={()=>confirm(true)}>{signoff?reviewLabel:"提交复核"}</button>}
      </div>
    </>}
    </>}
  </section>;
  return <>
    <div className="team-status">
      <span>{!current?"历史修订 · 只读":status}</span>
      <span>标注版本 #{version.label_version_id}</span><span>已保存 r{revision}</span>
      {!editable&&current&&<span>只读</span>}
      {user.role!=="student"&&showFocus&&!composing?<span className="team-question" title={focus.body}>{focus.kind==="return"?"医生意见":"学生疑问"}　{focus.body}</span>:
        editable&&user.role!=="student"&&<span>保存将新增修订，保留交接稿</span>}
    </div>
    <EditorSelectors location={query} indices={indices} allLabels={all} setAllLabels={setAll} locked={!canChange}
      labels={ds.labels} navigate={navigate} nativeFrames={shown?.planes}/>
    {(error||write.error||conflict)&&<div className="guide-error" role="alert">
      {conflict?"版本已变化或权限已更新，未覆盖其他人的修改。":error||write.error}
      <button className="btn" disabled={write.busy||saving} onClick={reloadAssignment}>{conflict?"放弃未保存内容并刷新":"重新读取"}</button>
    </div>}
    {shown?.planes?<fieldset className="imaging-frame-state" aria-busy={!frame} disabled={write.busy||conflict||confirming}>
      <EditSlice key={a.state+"/"+(history??"latest")+"/"+reload+"/"+focusVisit} query={shown.query} frame={shown.frame}
        indices={indices} requestedIndex={indices[plane]} onBrowse={move} nativeFrames={shown.planes} onNavigate={navigate}
        pending={!frame} switchingContext={shown.query.plane!==plane||shown.query.label_value!==label}
        allLabels={all} labels={ds.labels} privateCase direct={direct} onDirect={setDirect} onDirty={setDirty}
        ours={false} onOpen={()=>{}} history={edits} historyError={historyError} neighbor={frame?neighbor:null} lastSource={lastSource}
        onLock={setSaving} onRefresh={reloadAssignment} onReopen={()=>{}}
        onSaved={(_,next)=>{setNeighbor(null);if(next&&frame)setIndices(prev=>({...prev,[plane]:frame.slice_index+1}));}}
        team={{scope:user.user_id+"/"+id+(returns.length&&lastSnapshot?"/"+lastSnapshot.snapshot_id:""),path,
          loader,guard:guard(a),editable,vision:project?.external_allowed===true,
          save,accept,controls,versions,focus:showFocus?focus.location.box:undefined,
          focusKind:focus?.kind==="return"?"return":"question",
          question:composing?{box,onBox:setBox,title:composing==="return"?"标记返修位置":"框选提问"}:undefined}}/>
    </fieldset>:!error&&<p role="status">正在加载三个切面…</p>}
    <div className="co co-integrated">
    <dialog ref={dialog} className="co-dialog" onCancel={e=>{e.preventDefault();if(!write.busy)confirm(false);}}>
      <h2>{signoff==="finalize"?"确认此版本通过终审？":signoff?"将整例提交给医生？":"将整例提交给研究生？"}</h2>
      <p>{a.case_id} · r{version.revision} · {questions.length} 条疑问{returns.length>0?" · "+returns.length+" 条医生意见":""}</p>
      {signoff==="send_doctor"&&lastSnapshot?.stage==="return"&&stageStart===revision&&<p>本轮没有修改标注，将按原稿再次送审。</p>}
      {signoff?<p>{signoff==="finalize"?"确认后将记录你的审核结果，本例移入历史记录。":
        "提交给 "+a.doctor_id+" 后，仍可从历史记录查看复核稿。"}</p>:
        <p>接收人 {a.reviewer_id}。提交后当前版本将锁定，你仍可在「已提交」里查看。</p>}
      <div className="co-end"><button disabled={write.busy} onClick={()=>confirm(false)}>{signoff?"继续查看":"继续标注"}</button>
        <button className="co-primary" disabled={write.busy} onClick={()=>change("submit")}>{signoff==="finalize"?"确认通过":"确认提交"}</button></div>
    </dialog>
    </div>
  </>;
}

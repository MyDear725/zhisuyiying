import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { planes } from "../lib/imaging";
import { currentLabelStyle } from "../lib/volumeLabels";
import { LinkedSliceContext, bounded, dimensions, positionFor, volumePlanes, type PlaneIndices, type VolumePlane, type VolumePosition } from "../lib/linkedSlices";
import type { Orientation } from "../lib/api";
import type { GrayImage, WindowLevel } from "../lib/render";
import { SliceViewer, type Overlay, type SliceViewerHandle } from "./SliceViewer";
import "./VolumeViewer.css";

export type { PlaneIndices, VolumePlane } from "../lib/linkedSlices";
export { volumePlanes } from "../lib/linkedSlices";
export interface VolumeFrame {
  gray:GrayImage & {case_id:string}; slice_index:number; total:number; spacing?:number[];
  currentMask?:Uint8Array;
  orientation?:Orientation; overlays?:Overlay[]; labelLayers?:Record<number, Overlay>; wl?:WindowLevel;
}
export type VolumeFrameLoader = (plane:VolumePlane,index:number|undefined,signal:AbortSignal)=>Promise<VolumeFrame>;
export type FrameGroup = Record<VolumePlane,VolumeFrame>;
export const grayWindow = {window:255,level:127.5};
export function pixelAspect(frame:Pick<VolumeFrame,"spacing">) {
  const [dy,dx] = frame.spacing ?? [];
  return dy > 0 && dx > 0 && Number.isFinite(dy/dx) ? dy/dx : 1;
}
function indicesOf(frames:FrameGroup):VolumePosition {
  return {axial:frames.axial.slice_index,coronal:frames.coronal.slice_index,sagittal:frames.sagittal.slice_index};
}

type ViewId = VolumePlane | "surface";

function ExpandButton({title, expanded, toggle}: {title:string; expanded:boolean; toggle:()=>void}) {
  const label = expanded ? "还原四宫格" : "展开" + title + "视图";
  return <button type="button" className="volume-expand" aria-expanded={expanded}
    aria-label={label} title={expanded ? "还原四宫格 (Esc)" : label} onClick={toggle}>
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={expanded ? "M21 3l-7 7m0-6v6h6M3 21l7-7m-6 0h6v6" : "M14 10l7-7m-7 0h7v7M10 14l-7 7m7 0H3v-7"}/>
    </svg>
  </button>;
}

interface PaneProps {
  preview?:boolean;
  labelTransparency?:number;
  cellClass?: string; expandButton?: ReactNode;
  plane:VolumePlane; index:number; frame:VolumeFrame; go:(i:number)=>void;
  onActivate?:(i:number)=>void; locked:boolean; waiting:boolean; visibleLabel?:number | null; loadingSource?:boolean;
}
function PlanePane({plane,index,frame,go,onActivate,locked,waiting,visibleLabel,loadingSource,cellClass="",expandButton,labelTransparency=50,preview}:PaneProps) {
  const viewer=useRef<SliceViewerHandle>(null);
  const highlight=useMemo(()=>currentLabelStyle(labelTransparency),[labelTransparency]);
  const title=planes[plane];
  const overlays=useMemo(()=>{
    if (loadingSource) return undefined;
    if (!frame.labelLayers) return frame.overlays;
    if (visibleLabel == null) return Object.values(frame.labelLayers);
    const layer = frame.labelLayers[visibleLabel];
    return layer ? [layer] : [];
  },[frame, visibleLabel, loadingSource]);
  return <section className={"volume-pane"+cellClass} data-plane={plane} aria-label={title+"视图"}>
    <header><strong>{title}</strong><span>{frame.slice_index+1} / {frame.total}</span>
      {onActivate && <button type="button" disabled={locked || waiting} onClick={()=>onActivate(frame.slice_index)}
        aria-label={"切换到"+title} title={preview ? "以"+title+"跳转、浏览缩略图并开始标注" : undefined}>
        {preview ? "设为主切面" : "切换"}
      </button>}
      {expandButton}
    </header>
    <SliceViewer preview={preview} scaleWithContainer={!!expandButton} ref={viewer} image={frame.gray} wl={frame.wl ?? grayWindow} canvasTestId={"volume-canvas-"+plane}
      pixelAspect={pixelAspect(frame)} orientation={frame.orientation} overlays={overlays}
      mask={frame.currentMask ?? null} showMask={!!frame.currentMask && labelTransparency<100}
      maskFill={highlight.fill} maskLine={highlight.line} maskUnderOverlays maskVersion={0} editable={false} tool="pan" brushSize={1}/>
    {!preview && <footer><input aria-label={title+"切片位置"} type="range" min={0} max={frame.total-1} value={index}
      disabled={locked} onChange={e=>go(Number(e.target.value))}/>
      <button type="button" onClick={()=>viewer.current?.actualSize()} aria-label={title+"原始比例"}>1:1</button>
      <button type="button" onClick={()=>viewer.current?.fit()} aria-label={"适应"+title+"窗口"}>适应</button></footer>}
  </section>;
}
interface ViewerProps {
  preview?:boolean;
  labelTransparency?:number;
  volumeKey:string; prepared?:FrameGroup; loadFrame?:VolumeFrameLoader; initialIndices?:PlaneIndices; indices?:PlaneIndices;
  onSlice?:(plane:VolumePlane,index:number)=>void; onMove?:(pos:VolumePosition)=>void;
  activePlane?:VolumePlane; activeContent?:ReactNode; overview?:ReactNode;
  onActivatePlane?:(plane:VolumePlane,index:number)=>void; disableActivation?:boolean; visibleLabel?:number | null;
}

export function VolumeViewer({volumeKey,prepared,loadFrame,initialIndices,indices,onSlice,onMove,activePlane,activeContent,overview,onActivatePlane,disableActivation=false,visibleLabel,labelTransparency,preview}:ViewerProps) {
  const [local,setLocal]=useState<PlaneIndices>(initialIndices ?? {});
  const [loaded,setLoaded]=useState<{group:FrameGroup;source:VolumeFrameLoader;key:string}>();
  const [error,setError]=useState("");
  const [retry,setRetry]=useState(0);
  const group=prepared ?? (loaded?.key===volumeKey ? loaded.group : undefined);
  const anchor=activePlane ?? volumePlanes.find(p=>indices?.[p]!=null) ?? volumePlanes.find(p=>initialIndices?.[p]!=null) ?? "coronal";
  const requested={...local,...indices};
  const displayed=group ? indicesOf(group) : undefined;
  const refFrame=group?.[anchor];
  const size=refFrame && dimensions(anchor,refFrame.total,refFrame.gray.width,refFrame.gray.height);
  const target=size && displayed ? positionFor(size,{...displayed,...local,...(prepared ? indices : {})},anchor,requested[anchor]) : undefined;
  // All three image/mask pairs are published together, even when a response arrives out of order.
  const targetKey=JSON.stringify(volumePlanes.map(p=>target?.[p] ?? requested[p]));
  useEffect(()=>{
    if(prepared || !loadFrame)return;
    if(loaded?.key===volumeKey && loaded.source===loadFrame && target && volumePlanes.every(p=>target[p]===loaded.group[p].slice_index))return;
    const controller=new AbortController();
    async function read(loader:VolumeFrameLoader) {
      const ready={} as FrameGroup;
      let next=target;
      if(!next) {
        const first=await loader(anchor,requested[anchor],controller.signal);
        ready[anchor]=first;
        next=positionFor(dimensions(anchor,first.total,first.gray.width,first.gray.height),requested,anchor,first.slice_index);
      }
      await Promise.all(volumePlanes.map(async p=>{
        if(ready[p])return;
        const cached=loaded?.key===volumeKey && loaded.source===loader ? loaded.group[p] : undefined;
        ready[p]=cached?.slice_index===next[p] ? cached : await loader(p,next[p],controller.signal);
      }));
      if(!controller.signal.aborted){setLoaded({group:ready,key:volumeKey,source:loader});setError("");}
    }
    setError("");
    read(loadFrame).catch(e=>{if(!controller.signal.aborted)setError(e instanceof Error?e.message:String(e));});
    return ()=>controller.abort();
  },[volumeKey,loadFrame,prepared,anchor,targetKey,retry]);

  const requestedRef=useRef(target);
  requestedRef.current=target;
  const waiting=!!target && !!displayed && volumePlanes.some(p=>target[p]!==displayed[p]);
  function advance(delta:number) {
    const from=requestedRef.current;
    if(disableActivation || !from || !size || !delta)return;
    const next={} as VolumePosition;
    for(const p of volumePlanes)next[p]=bounded(from[p]+delta,size[p]);
    if(volumePlanes.every(p=>from[p]===next[p]))return;
    requestedRef.current=next;
    if(onMove)onMove(next);
    else {
      setLocal(next);
      for(const p of volumePlanes)if(next[p]!==from[p])onSlice?.(p,next[p]);
    }
  }
  function seek(p:VolumePlane,index:number) {
    const from=requestedRef.current;
    if(from)advance(index-from[p]);
  }
  const hasActive=!!activePlane && !!activeContent;
  const order=useMemo(()=>hasActive ? [activePlane!,...volumePlanes.filter(p=>p!==activePlane)] : volumePlanes,[activePlane,hasActive]);
  const loadingSource = visibleLabel !== undefined && !!loaded && loaded.source !== loadFrame;
  const quad = hasActive && !!overview;
  const [expanded,setExpanded] = useState<ViewId | null>(null);
  useLayoutEffect(()=>{setExpanded(null);},[volumeKey]);
  useLayoutEffect(()=>{
    // When the user changes editing plane, keep a maximized slice on the new editor.
    setExpanded(id=>id && id!=="surface" ? activePlane ?? null : id);
  },[activePlane]);
  useEffect(()=>{
    if (!expanded) return;
    function restore(event:KeyboardEvent) {
      if (event.key==="Escape" && !event.defaultPrevented) setExpanded(null);
    }
    window.addEventListener("keydown",restore);
    return ()=>window.removeEventListener("keydown",restore);
  },[expanded]);
  function cellClass(id:ViewId) {
    if (!quad) return "";
    return " volume-cell"+(expanded===id?" is-expanded":expanded?" is-concealed":"");
  }
  function expandButton(id:ViewId) {
    return quad && <ExpandButton title={id==="surface"?"3D 全景":planes[id]} expanded={expanded===id}
      toggle={()=>setExpanded(current=>current===id?null:id)}/>;
  }
  return <div className={"volume-viewer"+(hasActive?" has-active":"")+(quad?" volume-quad":"")}
    aria-label={quad?"四宫格影像浏览":"三平面浏览"} aria-busy={waiting || loadingSource || (!group && !error)}>
    {error && <div role="alert" className="volume-pane-state">{error}<button onClick={()=>setRetry(x=>x+1)}>重新读取</button></div>}
    {group && displayed && target ? order.map(p=>{
      const frame=group[p];
      return <LinkedSliceContext.Provider key={p} value={{plane:p,advance}}>
        {hasActive && p===activePlane ? <div className={"volume-active"+cellClass(p)} data-plane={p}>
          {activeContent}{expandButton(p)}
        </div> :
          <PlanePane preview={preview} labelTransparency={labelTransparency} cellClass={cellClass(p)} expandButton={expandButton(p)} plane={p} frame={frame} index={target[p]} go={i=>seek(p,i)} locked={disableActivation} waiting={waiting} visibleLabel={visibleLabel} loadingSource={loadingSource}
            onActivate={onActivatePlane && (i=>onActivatePlane(p,i))}/>}
      </LinkedSliceContext.Provider>;
    }) : !error && <p role="status">正在读取三视图…</p>}
    {quad ? <section className={"volume-overview"+cellClass("surface")} aria-label="3D 全景视图">
      {overview}{expandButton("surface")}
    </section> : <p className="volume-hint">三视图联动 · 滚轮同步翻片。Ctrl＋滚轮缩放。</p>}
  </div>;
}

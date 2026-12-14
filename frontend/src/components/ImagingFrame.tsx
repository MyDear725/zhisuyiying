import { useEffect, useMemo, useRef, useState } from "react";
import { fetchFrame, frameUrl, integerBox, planes, type Box, type FrameQuery, type LoadedFrame, type Point } from "../lib/imaging";
import { VolumeOverview } from "./VolumeOverview";
import { SliceViewer, type Overlay, type SliceViewerHandle, type Tool } from "./SliceViewer";
import type { RGBA } from "../lib/render";
import type { ReactNode } from "react";
import { dimensions, positionFor, volumePlanes, type VolumePosition } from "../lib/linkedSlices";
import { VolumeViewer, grayWindow, pixelAspect, type VolumePlane, type PlaneIndices, type FrameGroup } from "./VolumeViewer";
export { grayWindow } from "./VolumeViewer";

export type NativeFrames = Record<VolumePlane,LoadedFrame>;
type Snapshot = {query:FrameQuery; frame:LoadedFrame; planes?:NativeFrames};

export function useFrame(query: FrameQuery | null, reload = 0, indices?:PlaneIndices) {
  const key = query ? JSON.stringify([frameUrl(query),reload,indices && volumePlanes.map(p=>indices[p])]) : "";
  const [result,setResult] = useState<{key:string; error?:string; shown?:Snapshot}>({key:""});
  const previous=useRef<Snapshot>();
  useEffect(() => {
    if (!query) return;
    const abort = new AbortController();
    async function read(q:FrameQuery):Promise<Snapshot> {
      const same = previous.current;
      const prior = same && same.query.case_id===q.case_id && same.query.task_id===q.task_id &&
        same.query.label_version_id===q.label_version_id ? same.planes : undefined;
      const plane=q.plane as VolumePlane;
      // The editable plane supplies the authoritative revision for both companion masks.
      const frame=await fetchFrame(q,abort.signal);
      if(!indices || abort.signal.aborted)return {query:q,frame};
      const size=dimensions(plane,frame.total,frame.width,frame.height);
      const initial:PlaneIndices={};
      for(const p of volumePlanes) initial[p]=indices[p] ?? prior?.[p].slice_index;
      const position=positionFor(size,initial,plane,frame.slice_index);
      const frames={} as NativeFrames;
      frames[plane]=frame;
      await Promise.all(volumePlanes.filter(p=>p!==plane).map(async p=>{
        const cached=prior?.[p];
        if(cached && cached.revision===frame.revision && cached.slice_index===position[p]) {
          frames[p]=cached;
        } else {
          frames[p]=await fetchFrame({...q,plane:p,slice_index:position[p],display_only:true,
            include_labels:q.label_version_id!=null,view_revision:q.label_version_id!=null?frame.revision:undefined},abort.signal);
        }
      }));
      return {query:q,frame,planes:frames};
    }
    read(query).then(shown=>{
      if (!abort.signal.aborted) { previous.current=shown;setResult({key,shown}); }
    }).catch(err=>{
      if (!abort.signal.aborted)setResult(prev=>({...prev,key,error:err.message}));
    });
    return () => abort.abort();
  },[key]);
  const last=result.shown;
  const shown=last && query && last.query.case_id===query.case_id && last.query.task_id===query.task_id &&
    last.query.label_version_id===query.label_version_id ? last : undefined;
  const current=result.key===key;
  return {shown, frame:current && !result.error ? shown?.frame : undefined, error:current ? result.error : undefined};
}

function Thumbnail({query}:{query: FrameQuery}) {
  const {frame,error} = useFrame(query);
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(()=>{
    if (!frame || !ref.current) return;
    const canvas = ref.current;
    const source=document.createElement("canvas");
    source.width=frame.width;source.height=frame.height;
    const raw=source.getContext("2d");
    if (!raw) return;
    const img = raw.createImageData(frame.width,frame.height);
    frame.gray.data.forEach((v,i) => { img.data.fill(v,4*i,4*i+3); img.data[i*4+3]=255; });
    raw.putImageData(img,0,0);
    const aspect=pixelAspect(frame);
    const scale=144/Math.max(frame.width,frame.height*aspect);
    canvas.width=Math.max(1,Math.round(frame.width*scale));
    canvas.height=Math.max(1,Math.round(frame.height*aspect*scale));
    canvas.getContext("2d")?.drawImage(source,0,0,canvas.width,canvas.height);
  },[frame]);
  return error ? <span title={error}>读取失败</span> : <canvas ref={ref} aria-hidden="true"/>;
}

interface Props {
  query: FrameQuery; frame: LoadedFrame; onSlice: (index:number)=>void;
  onPlane?:(plane:VolumePlane,index:number)=>void; indices?:PlaneIndices; onBrowse?:(plane:VolumePlane,index:number)=>void;
  nativeFrames:NativeFrames; allLabels?:boolean; labelTransparency?:number;
  tool: Tool; box?: number[] | null; seed?: Point | null; focus?: Box | null;
  onBox?: (box: Box)=>void; onPoint?: (x:number,y:number)=>void; disabled?: boolean;
  requestedIndex?:number; navLocked?: boolean; mask?: Uint8Array; showMask?:boolean; overlays?:Overlay[]; brushSize?:number;
  onStrokeStart?:()=>void; onStrokeEnd?:(changed:boolean)=>void; onStrokeCancel?:()=>void;
  children?: ReactNode;
}
export function ImagingFrame({query,frame,onSlice,tool,box,seed,focus,onBox,onPoint,disabled,navLocked,requestedIndex,mask,showMask,overlays,
  brushSize,onStrokeStart,onStrokeEnd,onStrokeCancel,children,onPlane,indices,onBrowse,nativeFrames,allLabels=false,labelTransparency=50}:Props) {
  const viewer = useRef<SliceViewerHandle>(null);
  const [drag,setDrag] = useState<number[] | null>(null);
  const [thumbs,setThumbs] = useState(false);
  const volumeKey = JSON.stringify([query.task_id,query.case_id,query.label_version_id]);
  const index = frame.slice_index;
  const position = requestedIndex ?? index;
  const plane=query.plane as VolumePlane;
  const size=dimensions(plane,frame.total,frame.width,frame.height);
  const displayed:VolumePosition={axial:nativeFrames.axial.slice_index,sagittal:nativeFrames.sagittal.slice_index,coronal:nativeFrames.coronal.slice_index};
  const target=positionFor(size,{...displayed,...indices},plane,position);
  function move(to:VolumePosition) {
    if(navLocked)return;
    for(const p of volumePlanes)onBrowse?.(p,to[p]);
    if(to[plane]!==position)onSlice(to[plane]);
  }
  function seek(i:number) {move(positionFor(size,target,plane,i));}
  const highlight=useMemo(()=>{
    const opacity=(100-labelTransparency)/100;
    // Keep the edge readable over the fill, fading both completely at 100%.
    const fill:RGBA=[0,153,255,Math.round(255*opacity)];
    const line="rgba(66,190,255,"+Math.sqrt(opacity)+")";
    return {fill,line};
  },[labelTransparency]);
  const group=useMemo(()=>{
    const frames={} as FrameGroup;
    for(const p of volumePlanes) {
      const f=nativeFrames[p], selected=f.layers[query.label_value];
      const layers:Overlay[]=[];
      const alpha=highlight.fill[3];
      if(alpha && allLabels) {
        for(const layer of Object.values(f.layers)) {
          const [r,g,b]=layer.palette[1];
          layers.push({...layer,palette:{1:[r,g,b,alpha]}});
        }
      } else if(alpha && showMask && selected) {
        layers.push({labels:selected.labels,palette:{1:highlight.fill},contour:[{value:1,color:highlight.line}]});
      }
      frames[p]={...f,overlays:layers};
    }
    return frames;
  },[nativeFrames,query.label_value,showMask,allLabels,highlight]);
  const visibleOverlays=allLabels ? group[plane].overlays : overlays;
  const first = Math.min(Math.max(0,index-2), Math.max(0, frame.total-5));
  return <section className="image-stage imaging-stage" aria-label="原图切片">
    <VolumeViewer volumeKey={volumeKey} prepared={group}
      overview={<VolumeOverview key={volumeKey}
        query={query} revision={frame.revision}/>} indices={target} onMove={move} activePlane={plane}
      disableActivation={navLocked} onActivatePlane={onPlane} activeContent={<>
    <header className="image-stage-top">
      <strong>{planes[query.plane] ?? query.plane}</strong>
      <span><span className="sr-only">第 </span>{index+1} / {frame.total}<span className="sr-only"> 片</span></span>
    </header>
    <SliceViewer scaleWithContainer ref={viewer} className="guided-viewer" image={frame.gray} pixelAspect={pixelAspect(frame)} orientation={frame.orientation} wl={grayWindow}
      mask={mask ?? frame.saved} maskVersion={frame.revision} showMask={!allLabels && !!showMask && labelTransparency<100} maskFill={highlight.fill}
      maskLine={highlight.line} maskUnderOverlays editable={!allLabels && !disabled} tool={allLabels?"pan":tool} brushSize={brushSize ?? 3}
      overlays={visibleOverlays} box={drag ?? box} focusBox={focus ?? (seed ? [seed[0]-.5,seed[1]-.5,seed[0]+1.5,seed[1]+1.5] : null)}

      onBoxChange={setDrag} onBoxCancel={()=>setDrag(null)} onBoxComplete={raw=>{setDrag(null);onBox?.(integerBox(raw,frame.width,frame.height));}}
      onPoint={onPoint} onStrokeStart={onStrokeStart} onStrokeEnd={onStrokeEnd} onStrokeCancel={onStrokeCancel}/>
    <footer className="volume-main-tools">
      <button type="button" aria-label="缩小" title="缩小" onClick={()=>viewer.current?.zoomBy(.8)}>−</button>
      <button type="button" aria-label="放大" title="放大" onClick={()=>viewer.current?.zoomBy(1.25)}>＋</button>
      <button type="button" onClick={()=>viewer.current?.actualSize()} title="最小平面像素按一个屏幕 CSS 像素显示">1:1</button>
      <button type="button" aria-label="适应窗口" onClick={()=>viewer.current?.fit()}>适应</button>
    </footer>
    </>}/>
    {children}
    <div className="slice-navigation"><button disabled={navLocked || position===0} onClick={()=>seek(position-1)}>上一片</button>
      <input aria-label="切片位置" type="range" min={0} max={frame.total-1} disabled={navLocked} value={position} onChange={e=>seek(Number(e.target.value))}/>
      <button disabled={navLocked || position===frame.total-1} onClick={()=>seek(position+1)}>下一片</button></div>
    <div className="imaging-strip-actions"><button aria-expanded={thumbs} onClick={()=>setThumbs(!thumbs)}>切片缩略图</button>
      <label>跳转到第 <input type="number" aria-label="切片编号" min={1} max={frame.total} disabled={navLocked}
        key={index} defaultValue={index+1} onKeyDown={e=>{if(e.key==="Enter") e.currentTarget.blur();}} onBlur={e=>{
          const n=Number(e.target.value); if(Number.isInteger(n) && n>=1 && n<=frame.total && n!==index+1) seek(n-1);
          else e.target.value=String(index+1);
        }}/> 片</label></div>
    {thumbs && <div className="slice-filmstrip imaging-strip">{Array.from({length:Math.min(5,frame.total)},(_,j)=>first+j).map(i=>
      <button key={i} aria-label={`查看第 ${i+1} 张切片`} aria-pressed={i===index} disabled={navLocked} onClick={()=>seek(i)}>
        <Thumbnail query={{case_id:query.case_id,task_id:query.task_id,plane:query.plane,label_value:query.label_value,slice_index:i}}/>
        <span>{i+1}</span></button>)}</div>}
  </section>;
}

import { useEffect, useRef, useState } from "react";
import { fetchFrame, frameUrl, integerBox, planes, type Box, type FrameQuery, type LoadedFrame, type Point } from "../lib/imaging";
import { SliceViewer, type Overlay, type SliceViewerHandle, type Tool } from "./SliceViewer";
import type { ReactNode } from "react";

export const grayWindow = { window:255, level:127.5 };

function pixelAspect(frame:LoadedFrame) {
  const [dy,dx]=frame.spacing ?? [];
  const aspect=dy/dx;
  return Number.isFinite(aspect) && dy>0 && dx>0 ? aspect : 1;
}

export function useFrame(query: FrameQuery | null, reload = 0) {
  const key = query ? frameUrl(query) + "#" + reload : "";
  const [result,setResult] = useState<{key:string; frame?:LoadedFrame; error?:string}>({key:""});
  useEffect(() => {
    if (!query) return;
    const abort = new AbortController();
    fetchFrame(query,abort.signal).then(frame => setResult({key,frame})).catch(err => {
      if (!abort.signal.aborted) setResult({key,error:err.message});
    });
    return () => abort.abort();
  },[key]);
  return result.key === key ? result : {key};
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
  tool: Tool; box?: number[] | null; seed?: Point | null; focus?: Box | null;
  onBox?: (box: Box)=>void; onPoint?: (x:number,y:number)=>void; disabled?: boolean;
  navLocked?: boolean; mask?: Uint8Array; showMask?:boolean; overlays?:Overlay[]; brushSize?:number;
  onStrokeStart?:()=>void; onStrokeEnd?:(changed:boolean)=>void; onStrokeCancel?:()=>void;
  children?: ReactNode;
}
export function ImagingFrame({query,frame,onSlice,tool,box,seed,focus,onBox,onPoint,disabled,navLocked,mask,showMask,overlays,
  brushSize,onStrokeStart,onStrokeEnd,onStrokeCancel,children}:Props) {
  const viewer = useRef<SliceViewerHandle>(null);
  const [drag,setDrag] = useState<number[] | null>(null);
  const [thumbs,setThumbs] = useState(false);
  const index = frame.slice_index;
  const first = Math.min(Math.max(0,index-2), Math.max(0, frame.total-5));
  return <section className="image-stage imaging-stage" aria-label="原图切片">
    <div className="image-stage-top"><span>{planes[query.plane] ?? query.plane} · 第 {index+1} / {frame.total} 片</span>
      <div><button type="button" onClick={()=>viewer.current?.zoomBy(1.25)}>放大</button>
      <button type="button" onClick={()=>viewer.current?.zoomBy(.8)}>缩小</button>
      <button type="button" onClick={()=>viewer.current?.fit()}>适应窗口</button></div></div>
    <SliceViewer ref={viewer} className="guided-viewer" image={frame.gray} pixelAspect={pixelAspect(frame)} orientation={frame.orientation} wl={grayWindow}
      mask={mask ?? frame.saved} maskVersion={frame.revision} showMask={showMask ?? false} maskFill={[248,200,78,65]}
      maskLine="#ffe187" maskUnderOverlays editable={!disabled} tool={tool} brushSize={brushSize ?? 3}
      overlays={overlays} box={drag ?? box} focusBox={focus ?? (seed ? [seed[0]-.5,seed[1]-.5,seed[0]+1.5,seed[1]+1.5] : null)}
      onBoxChange={setDrag} onBoxCancel={()=>setDrag(null)} onBoxComplete={raw=>{setDrag(null);onBox?.(integerBox(raw,frame.width,frame.height));}}
      onPoint={onPoint} onStrokeStart={onStrokeStart} onStrokeEnd={onStrokeEnd} onStrokeCancel={onStrokeCancel}/>
    {children}
    <div className="slice-navigation"><button disabled={navLocked || index===0} onClick={()=>onSlice(index-1)}>上一片</button>
      <input aria-label="切片位置" type="range" min={0} max={frame.total-1} disabled={navLocked} value={index} onChange={e=>onSlice(Number(e.target.value))}/>
      <button disabled={navLocked || index===frame.total-1} onClick={()=>onSlice(index+1)}>下一片</button></div>
    <div className="imaging-strip-actions"><button aria-expanded={thumbs} onClick={()=>setThumbs(!thumbs)}>切片缩略图</button>
      <label>跳转到第 <input type="number" aria-label="切片编号" min={1} max={frame.total} disabled={navLocked}
        key={index} defaultValue={index+1} onKeyDown={e=>{if(e.key==="Enter") e.currentTarget.blur();}} onBlur={e=>{
          const n=Number(e.target.value); if(Number.isInteger(n) && n>=1 && n<=frame.total && n!==index+1) onSlice(n-1);
          else e.target.value=String(index+1);
        }}/> 片</label></div>
    {thumbs && <div className="slice-filmstrip imaging-strip">{Array.from({length:Math.min(5,frame.total)},(_,j)=>first+j).map(i=>
      <button key={i} aria-label={`查看第 ${i+1} 张切片`} aria-pressed={i===index} disabled={navLocked} onClick={()=>onSlice(i)}>
        <Thumbnail query={{case_id:query.case_id,task_id:query.task_id,plane:query.plane,label_value:query.label_value,slice_index:i}}/>
        <span>{i+1}</span></button>)}</div>}
  </section>;
}

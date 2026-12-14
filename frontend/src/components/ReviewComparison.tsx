import { useEffect, useRef, useState } from "react";
import { api, type SlicePayload } from "../lib/api";
import { b64ToBytes } from "../lib/mask";
import { defaultWL, grayCanvas, labelCanvas } from "../lib/render";
import { prepareSliceCanvas, sliceDisplay } from "../lib/sliceDisplay";

interface ComparisonFrame {
 index: number;
 image: SlicePayload;
 labels: Uint8Array;
 count: number;
}

function FrameImage({frame, value}: {frame:ComparisonFrame; value:number}) {
 const ref=useRef<HTMLCanvasElement>(null);
 useEffect(()=>{
  const canvas=ref.current;
  if(!canvas)return;
  const ctx=prepareSliceCanvas(canvas,sliceDisplay(frame.image.plane,frame.image.width,frame.image.height));
  ctx.drawImage(grayCanvas(frame.image,defaultWL(frame.image)),0,0);
  ctx.drawImage(labelCanvas(frame.labels,frame.image.width,frame.image.height,{[value]:[255,178,65,190]}),0,0);
 },[frame,value]);
 return <canvas ref={ref} aria-label={`第 ${frame.index+1} 片标签 ${value} 初稿轮廓`}/>;
}

export default function ReviewComparison({labelId,index,value,total,onSelect,disabled}:{
 labelId:number;index:number;value:number;total:number;onSelect:(index:number)=>void;disabled:boolean;
}) {
 const [frames,setFrames]=useState<ComparisonFrame[]>([]);
 const [error,setError]=useState("");
 useEffect(()=>{
  let active=true;setFrames([]);setError("");
  const indices=[index-1,index,index+1].filter(i=>i>=0&&i<total);
  Promise.all(indices.map(async i=>{
   const [image,raw]=await Promise.all([
    api.get<SlicePayload>(`/api/admin/labels/${labelId}/slices/${i}`),
    api.get<{labels:string}>(`/api/admin/labels/${labelId}/bi-jros/slices/${i}`)
   ]);
   const labels=b64ToBytes(raw.labels);
   return {index:i,image,labels,count:labels.reduce((sum,pixel)=>sum+Number(pixel===value),0)};
  })).then(result=>{if(active)setFrames(result);}).catch(e=>{if(active)setError((e as Error).message);});
  return ()=>{active=false;};
 },[labelId,index,value,total]);
 return <section className="review-comparison" aria-label="相邻切片原始标签对照">
  <strong>相邻切片对照 · 标签 {value}</strong>
  <p>橙色显示原始预测中的该标签，数字是每片的标签面积。点击切片可定位；面积变化只是复核线索。</p>
  {error?<p>对照图加载失败：{error}</p>:frames.length===0?<p>正在加载对照图…</p>:<div className="review-comparison-frames">
   {frames.map(frame=><button key={frame.index} disabled={disabled} aria-current={frame.index===index?"true":undefined}
    onClick={()=>onSelect(frame.index)}>
    <FrameImage frame={frame} value={value}/>
    <span>第 {frame.index+1} 片{frame.index===index?" · 当前":""}</span>
    <small>{frame.count} 像素{frame.count===0?" · 未预测到该标签":""}</small>
   </button>)}
  </div>}
 </section>;
}

import { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { bytesToB64 } from "../lib/mask";

type Measure = {dice:number; false_positive:number; false_negative:number; both_empty:boolean};
type Score = {available:true; before:Measure; after:Measure} | {available:false; reason:string};
interface Props {
  labelId:number; index:number; value:number; height:number; width:number; revision:number;
  mask:Uint8Array; version:number; raw:boolean; busy:boolean;
}

export default function SliceDicePreview({labelId,index,value,height,width,revision,mask,version,raw,busy}:Props) {
  // Brushes update the canvas buffer in place; version advances when the stroke finishes.
  const request = useMemo(()=>({
    path:`/api/admin/labels/${labelId}/classes/slices/${index}/preview-dice`,
    body:{height,width,revision,label_value:value,mask:bytesToB64(mask)},
  }),[labelId,index,value,height,width,revision,mask,version]);
  const [result,setResult]=useState<{request:typeof request; score?:Score; error?:string}>();
  const [retry,setRetry]=useState(0);
  useEffect(()=>{
    if(busy)return;
    let active=true;
    const timer=window.setTimeout(()=>{
      api.post<Score>(request.path,request.body).then(score=>{
        if(active)setResult({request,score});
      }).catch((e:Error)=>{if(active)setResult({request,error:e.message});});
    },90);
    return ()=>{active=false;window.clearTimeout(timer);};
  },[request,busy,retry]);

  const current=!busy && result?.request===request ? result : undefined;
  const score=current?.score;
  const change=score?.available ? score.after.dice-score.before.dice : 0;
  return <section className="slice-dice" aria-label="本片 Dice 对比" aria-live="polite">
    <div className="slice-dice-heading"><strong>本片 Dice</strong><small>第 {index+1} 片 · 标签 {value}</small></div>
    {score?.available ? <>
      <div className="slice-dice-values">
        <div><small>修改前（已保存）</small><b>{score.before.dice.toFixed(5)}</b></div>
        <span aria-hidden="true">→</span>
        <div><small>{raw?"原粗框建议":"当前预览"}</small><b>{score.after.dice.toFixed(5)}</b></div>
      </div>
      <div className="slice-dice-change" data-direction={Math.sign(change)}>
        {change>0?"上升 "+change.toFixed(5):change<0?"下降 "+(-change).toFixed(5):"持平"}
        {score.before.both_empty && score.after.both_empty ? " · 参考和轮廓均为空" :
         score.before.both_empty ? " · 修改前与参考均为空" : score.after.both_empty ? " · 预览与参考均为空" : ""}
      </div>
      <small>对照本地 Testseg，整片多标 {score.before.false_positive} → {score.after.false_positive}，漏标 {score.before.false_negative} → {score.after.false_negative} 像素。</small>
    </> : current?.error ? <p>{current.error} <button className="btn" onClick={()=>{setResult(undefined);setRetry(n=>n+1);}}>重试评分</button></p>
      : <p>{score && !score.available ? score.reason : busy ? "正在更新预览…" : "正在计算本片 Dice…"}</p>}
  </section>;
}

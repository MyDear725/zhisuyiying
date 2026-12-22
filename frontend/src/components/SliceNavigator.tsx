import { ArchiveImage } from "../components/ArchiveImage";
import { useEffect, useState } from "react";

export default function SliceNavigator({caseId,total,index,onSelect,disabled=false,saved=[]}:{caseId:string;total:number;index:number;onSelect:(index:number)=>void;disabled?:boolean;saved?:number[]}) {
 const [page,setPage]=useState(Math.floor(index/12));const [filter,setFilter]=useState(false);const [jump,setJump]=useState(String(index+1));
 useEffect(()=>{setPage(Math.floor(index/12));setJump(String(index+1));},[caseId,index]);
 const pages=Math.ceil(total/12);
 const indices=filter?[...saved].sort((a,b)=>a-b):Array.from({length:Math.min(12,total-page*12)},(_,i)=>page*12+i);
 return <details className="slice-browser" open><summary>切片管理 · {total} 张{saved.length>0?` · 已保存 ${saved.length} 张`:""}</summary>
  <div className="slice-browser-controls"><form onSubmit={e=>{e.preventDefault();const n=Number(jump);if(Number.isInteger(n)&&n>=1&&n<=total)onSelect(n-1);}}><label>跳转到 <input aria-label="切片编号" type="number" min={1} max={total} value={jump} onChange={e=>setJump(e.target.value)} disabled={disabled}/> 张</label><button disabled={disabled}>跳转</button></form>
  {saved.length>0&&<label><input type="checkbox" checked={filter} onChange={e=>setFilter(e.target.checked)}/>只看已保存</label>}
  {!filter&&<div><button type="button" aria-label="前一组切片" disabled={disabled||page===0} onClick={()=>setPage(p=>p-1)}>‹</button><span> {page+1} / {pages} </span><button type="button" aria-label="后一组切片" disabled={disabled||page>=pages-1} onClick={()=>setPage(p=>p+1)}>›</button></div>}</div>
  <div className="slice-filmstrip">{indices.map(i=><button key={i} type="button" aria-label={`查看第 ${i+1} 张切片`} aria-pressed={index===i} disabled={disabled} onClick={()=>onSelect(i)} className={index===i?"selected":""}><ArchiveImage loading="lazy" src={`/api/thumbs/${caseId}/${i}.png`} alt=""/><span>{i+1}{saved.includes(i)?" · 已保存":""}</span></button>)}</div>
  <p>缩略图仅显示原始影像；“已保存”表示有保存记录，不代表已通过复核。</p>
 </details>;
}

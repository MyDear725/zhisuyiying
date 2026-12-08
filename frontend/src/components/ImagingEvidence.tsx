import { describe, intents, type DecodedRegion, type Intent, type Preview, type Score } from "../lib/imaging";

function EvidenceDetails({title,value}:{title:string;value:unknown}) {
  if (value==null || (typeof value==="object" && !Object.keys(value).length)) return null;
  return <details className="imaging-evidence"><summary>{title}</summary>
    {Array.isArray(value) ? <ul>{value.map((v,i)=><li key={i}>{describe(v)}</li>)}</ul> : <p>{describe(value)}</p>}</details>;
}

export function ImagingEvidence({preview,regions,selected,onToggle,onFocus,disabled}:{preview: Preview; regions:DecodedRegion[];
  selected:string[];onToggle:(id:string)=>void;onFocus:(id:string)=>void;disabled:boolean}) {
  return <section className="imaging-results" aria-label="逐处建议与证据"><h2>逐处建议</h2>
    <p className="small">{preview.run_mode==="model_plan"?"按视觉模型指令生成":preview.run_mode==="vision"?"视觉与本地联合复核":"本地复核"} · {describe(preview.summary ?? preview.reason)}</p>
    {regions.some(r=>r.status==="needs_review") && <p>勾选的区域已显示在预览中，可以取消勾选。</p>}
    {!!preview.degraded_reason && <p role="status">视觉服务未完成复核，显示本地结果。{describe(preview.degraded_reason)}</p>}
    {!regions.length && <p>此框内没有可接受的区域。可以保留原样或手动画笔修正。</p>}
    {regions.map((r,i)=><article className="imaging-region" key={r.region_id}>
      <label><input type="checkbox" checked={selected.includes(r.region_id)} disabled={disabled || !(r.add.some(Boolean)||r.remove.some(Boolean))}
        onChange={()=>onToggle(r.region_id)}/>区域 {i+1} · {intents[r.action as Intent] || "类别冲突"} <small>{r.status==="suggested"?"建议修改":"待确认"}</small></label>
      <button className="imaging-locate" onClick={()=>onFocus(r.region_id)}>定位区域 {i+1}</button>
      <p>{r.reason}</p><p className="small">新增 {r.add.reduce((a,v)=>a+(v?1:0),0)} · 删除 {r.remove.reduce((a,v)=>a+(v?1:0),0)} · 冲突 {r.conflict.reduce((a,v)=>a+(v?1:0),0)} 像素</p>
      <p className="small">{typeof r.with_without_prior_changed==="boolean" && (r.with_without_prior_changed?"同框关闭先验后轮廓改变。":"同框关闭先验后轮廓相同。")}
        {typeof r.boundary_shift_mm==="number" && " 边界位移 "+r.boundary_shift_mm.toFixed(2)+" mm"}</p>
      <EvidenceDetails title="局部证据与能量" value={{影像证据:r.evidence_ids ?? [],先验:r.prior_ids ?? [],来源:r.source_ids ?? [],
        能量变化:r.energy_delta ?? r.energy_terms ?? r.energy ?? {},位置:r.bbox,反证:r.counterevidence,视觉意见:r.vision_review}}/>
    </article>)}
    {preview.slice_context && <details><summary>框内已有标注</summary>
      <p>有标注覆盖的像素：{preview.slice_context.roi.covered_pixels}。</p>
      {Object.entries(preview.slice_context.roi.draft_label_counts).map(([label,count])=>
        <span key={label}>{label==="0"?"背景":"标签 "+label} · {count} 像素　</span>)}
      {preview.slice_context.roi.scope==="selected_channel" && <p>此任务按独立通道统计当前类别。</p>}
    </details>}
    <EvidenceDetails title="影像测量记录" value={preview.evidence}/>
    <EvidenceDetails title="参与复核的视图" value={preview.views_used}/>
    <EvidenceDetails title="知识来源" value={preview.citations}/>
    <EvidenceDetails title="工具回执与先验对照" value={preview.tool_receipts}/>
  </section>;
}
export function SelectionScore({score,error,loading}:{score:Score|null;error:string;loading:boolean}) {
  const format=(v:number|null|undefined)=>v==null?"—":v.toFixed(5);
  return <section className="imaging-score" aria-label="本片 Dice 对比"><h3>本片 Dice</h3>
    {!score ? <p>{error || (loading?"正在评估当前选择…":"生成预览后评估当前类别。")}</p>
      : score.available ? <><p>已保存 → 当前预览 <strong>{format(score.before)} → {format(score.after)}</strong></p>
        <p>单步变化 <strong>{score.delta!=null && score.delta>0?"+":""}{format(score.delta)}</strong></p>
        {score.counts?.after?.both_empty && <p>所选范围内，当前预览与参考均为空。</p>}
        {score.evaluated_pixels!=null && <p>本次评分覆盖 {score.evaluated_pixels} 像素。</p>}
        {score.cumulative_before!=null && <p>初稿 → 已保存 <strong>{format(score.cumulative_before)} → {format(score.before)}</strong></p>}</>
      : <p>此片无法评分。{score.reason}</p>}</section>;
}

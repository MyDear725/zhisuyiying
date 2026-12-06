export interface EvidenceRegion {
  votes: number;
  pixels: number[];
}

export interface CortexEvidence {
  mask: string;
  agreement_mask: string;
  proposed: number;
  kept: number;
  agreed: number;
  protected: number;
  weak?: number;
  weak_mask?: string;
  reason: string;
  intensity_available: boolean;
  reference: {available: boolean; case_id?: string; reason?: string};
  regions: EvidenceRegion[];
}

export type Decision = boolean | null;
type Props = {
  evidence: CortexEvidence;
  choices: Decision[];
  focus: number;
  onFocus: (index:number)=>void;
  onChoose: (choice:boolean)=>void;
  onRemaining: (useLocal:boolean)=>void;
  disabled: boolean;
  showWeak:boolean;
  onWeak:()=>void;
};

export default function CortexEvidencePanel({evidence, choices, focus, onFocus, onChoose, onRemaining, disabled, showWeak, onWeak}:Props) {
  const {reference, regions, agreed} = evidence;
  const group = regions[focus];
  const pending = choices.filter(v=>v===null).length;
  return <section className="cortex-evidence" aria-label="助手复核依据">
    <strong>助手复核 · 大脑皮层</strong>
    {reference.available ? <>
      <p>参考{reference.case_id==="oasis_atlas"?"图谱":"病例"} <b>{reference.case_id}</b> · Bi-JROS 配准</p>
      <p>在原皮层边界 3 mm 内检查未标注像素；邻片和参考都提示有皮层的位置也纳入检查。框内其他标签的 {evidence.protected} 个像素保留原类别。</p>
      <p>三项依据共同支持补入 <b>{agreed}</b> 像素。{regions.length>0 ? <>有 <b>{regions.length}</b> 处分歧，待确认 <b>{pending}</b> 处。</> : "没有需要逐处确认的分歧。"}</p>
      {!evidence.intensity_available && evidence.proposed>0 && <p>{evidence.reason}</p>}
      {!!evidence.weak&&<label><input type="checkbox" checked={showWeak} onChange={onWeak}/> 显示仅一项支持的 {evidence.weak} 个像素（紫色，保持原状）</label>}
      {group && <>
        <p className="evidence-legend"><i className="swatch add"/>新增预览 <i className="swatch pending"/>待确认 <i className="swatch focus"/>当前查看</p>
        <label>定位分歧区 <select value={focus} disabled={disabled} onChange={e=>onFocus(Number(e.target.value))}>
          {regions.map((g,i)=><option key={i} value={i}>第 {i+1} 区 · {g.pixels.length} 像素 · {choices[i]===null?"待确认":choices[i]?"已补入":"保持原状"}</option>)}
        </select></label>
        <dl className="evidence-votes">
          <dt>本片 T1 灰度</dt><dd>{!evidence.intensity_available?"依据不足":group.votes&1?"符合局部皮层范围":"超出局部皮层范围"}</dd>
          <dt>相邻片轮廓</dt><dd>{group.votes&2?"附近可见同标签":"附近未见同标签"}</dd>
          <dt>配准后参考</dt><dd>{group.votes&4?"此处标为皮层":"此处未标为皮层"}</dd>
        </dl>
        <div className="evidence-actions">
          <button className="btn" disabled={disabled} aria-pressed={choices[focus]===true} onClick={()=>onChoose(true)}>补入此区</button>
          <button className="btn" disabled={disabled} aria-pressed={choices[focus]===false} onClick={()=>onChoose(false)}>此区保持原状</button>
        </div>
        {pending>0 && <details><summary>批量处理剩余 {pending} 区</summary>
          <button className="btn" disabled={disabled} onClick={()=>onRemaining(true)}>仅补本片和邻片都支持的区域</button>
          <button className="btn" disabled={disabled} onClick={()=>onRemaining(false)}>其余全部保持原状</button>
        </details>}
      </>}
    </> : <p>{reference.reason}。本次只显示本片和邻片的复核建议，共 {evidence.kept} 像素。{evidence.reason}</p>}
  </section>;
}

import type { Box, DecodedRegion, Intent, Preview } from "./imaging";

export type ReviewAction = Intent | "widen" | "remove_component";
type ReviewCommand = ReviewAction | "keep" | "explain" | "clarify";

export function reviewCommand(input: string): ReviewCommand {
  const text=input.trim().toLowerCase();
  if(!text || /保存|外发|发送|上传/.test(text))return "clarify";
  if(/解释|依据是什么|为什么|证据/.test(text))return "explain";
  if(/[?？]|还是|是否|吗|要不要|不要|不用|不必|不需要|不想|不能|不应|不宜|别|不加|不补|不删|并不|不是|笔刷|画笔|线宽|字体/.test(text))return "clarify";
  const matches:ReviewCommand[]=[];
  if(/加粗|增粗|加宽|拓宽|扩宽|太窄|太细|过窄|过细|粗一[点些]|宽一[点些]/.test(text))matches.push("widen");
  else if(/少了|漏了|漏标|少标|缺了|少画|补入|补上|补一块/.test(text))matches.push("add");
  if(/多了|多标|多画|越出|多余|擦掉|删掉|去掉|移除|删除|去除|收窄|缩窄|太宽|太粗|细一[些点]|窄一[些点]/.test(text)){
    const whole=/整[块片]|整个[区块]|孤岛|孤立[块区]|连通[块域]/.test(text) && /擦掉|删掉|去掉|移除|删除|去除/.test(text);
    matches.push(whole?"remove_component":"remove");
  }
  if(/修边|修补边界|边界偏|边沿偏|边缘偏|边界不对|轮廓偏|调整边界/.test(text))matches.push("reshape");
  if(/保留原样|保持原样|维持原状|保持原状|保留原状|全部拒绝/.test(text))matches.push("keep");
  return matches.length===1?matches[0]:"clarify";
}

export function widenFeedback(preview:Preview, regions:DecodedRegion[], box:Box, spacing:number[], target:string) {
  const cx=(box[0]+box[2]-1)/2, cy=(box[1]+box[3]-1)/2;
  let nearest:DecodedRegion|undefined, distance=Infinity;
  let nearestX=0, nearestY=0;
  let total=0, protectedCount=0;
  for(const region of regions){
    const [x,y,u]=region.bbox, width=u-x;
    protectedCount+=region.conflict.reduce((n,v)=>n+Number(!!v),0);
    region.add.forEach((pixel,i)=>{
      if(!pixel)return;
      total++;
      const dx=(x+i%width-cx)*spacing[1], dy=(y+Math.floor(i/width)-cy)*spacing[0];
      const squared=dx*dx+dy*dy;
      if(squared<distance){
        nearest=region;distance=squared;nearestX=x+i%width;nearestY=y+Math.floor(i/width);
      }
    });
  }
  const prefix=target+"：已在框内沿当前轮廓向外检查一层。";
  if(!nearest)return {text:prefix+(protectedCount?"有 "+protectedCount+" 个候选像素与其他标签冲突。":"")
    +(regions.length?"没有可直接补入的位置。":(preview.reason ?? "没有得到可补入的候选。"))+" 本次没有加宽。",id:""};
  const r:DecodedRegion=nearest;
  const pixels=r.add.reduce((n,v)=>n+Number(!!v),0);
  const evidence=preview.evidence?.find(e=>e.region_id===r.region_id);
  let support="缺少可比较的邻片标注。";
  if(evidence && evidence.neighbor_measured_pixels>0){
    support=evidence.neighbor_support_pixels===0
      ?"邻片可比较的 "+evidence.neighbor_measured_pixels+" 个同位置样本均未标为当前类别，邻片没有支持这处加宽。"
      :"邻片可比的 "+evidence.neighbor_measured_pixels+" 个同位置样本中，"+evidence.neighbor_support_pixels+" 个也标为当前类别。";
  }
  return {text:prefix+"图割共找到 "+total+" 个可补像素。已定位最靠近框中心的区域 "+(regions.indexOf(r)+1)
    +"（图上 x="+nearestX+"，y="+nearestY+"），这一处可补 "+pixels+" 个像素。"+support+"请核对高亮位置是否就是你指的连接处。",id:r.region_id};
}

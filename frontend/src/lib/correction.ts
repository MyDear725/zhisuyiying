import type { SlicePayload } from "./api";

export type CorrectionMode = "add" | "remove" | "reshape";

export function difference(before: Uint8Array, after: Uint8Array) {
  const colors = new Uint8Array(before.length);
  let added = 0, removed = 0;
  for (let i = 0; i < before.length; i++) {
    if (before[i] === after[i]) continue;
    if (after[i]) { colors[i] = 1; added++; }
    else { colors[i] = 2; removed++; }
  }
  return { colors, added, removed };
}

export function applyBox(mask: Uint8Array, labels: Uint8Array, value: number, prediction: Uint8Array,
                         width: number, box: number[], mode: CorrectionMode) {
  const candidate = mask.slice();
  for (let y = Math.max(0,Math.ceil(box[1])); y < Math.min(mask.length/width,Math.ceil(box[3])); y++) {
    for (let x = Math.max(0,Math.ceil(box[0])); x < Math.min(width,Math.ceil(box[2])); x++) {
      const i = y*width+x;
      if (labels[i] && labels[i] !== value) continue;
      if (mode === "reshape") candidate[i] = prediction[i];
      else if (prediction[i]) candidate[i] = mode === "add" ? 1 : 0;
    }
  }
  return candidate;
}

// Match the neighborhood of the demonstrated edit on one adjacent slice.
// Only the signed edit is transferred. The target's existing labels gate each change.
export function transferEdit(source: SlicePayload, target: SlicePayload, diff: Uint8Array,
                             targetLabels: Uint8Array, value: number) {
  const {width:w,height:h} = source;
  let left=w, right=-1, top=h, bottom=-1;
  diff.forEach((v,i)=>{if(v){const x=i%w,y=Math.floor(i/w);left=Math.min(left,x);right=Math.max(right,x);top=Math.min(top,y);bottom=Math.max(bottom,y);}});
  if (right<0) throw new Error("先在当前片示范一处修改。");
  const x0=Math.max(0,left-6), x1=Math.min(w-1,right+6);
  const y0=Math.max(0,top-6), y1=Math.min(h-1,bottom+6);
  let best=-Infinity, dx=0, dy=0;
  for(let sy=-3;sy<=3;sy++) for(let sx=-3;sx<=3;sx++){
    if(x0+sx<0||x1+sx>=w||y0+sy<0||y1+sy>=h) continue;
    let a=0,b=0,aa=0,bb=0,ab=0,n=0;
    for(let y=y0;y<=y1;y++) for(let x=x0;x<=x1;x++){
      const p=source.data[y*w+x], q=target.data[(y+sy)*w+x+sx];
      a+=p;b+=q;aa+=p*p;bb+=q*q;ab+=p*q;n++;
    }
    const denom=Math.sqrt(Math.max(0,aa-a*a/n)*Math.max(0,bb-b*b/n));
    if(denom<1e-6) continue;
    const score=(ab-a*b/n)/denom - .002*(sx*sx+sy*sy);
    if(score>best){best=score;dx=sx;dy=sy;}
  }
  if(best<.55) throw new Error("相邻片局部灰度匹配不足，请直接在该片检查。");
  const result=targetLabels.map(v=>Number(v===value));
  let blocked=0;
  diff.forEach((v,i)=>{
    if(!v)return;
    const j=i+dy*w+dx;
    if(v===1 && targetLabels[j]===0) result[j]=1;
    else if(v===2 && targetLabels[j]===value) result[j]=0;
    else if(v===1 && targetLabels[j]!==value) blocked++;
  });
  return {result,dx,dy,blocked};
}

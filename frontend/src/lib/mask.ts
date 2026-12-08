// 掩膜 base64 编解码（行优先 uint8，每像素 1 字节）与绘制工具

export function b64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function bytesToB64(bytes: Uint8Array): string {
  let s = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    s += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(s);
}

/** 在 (fx, fy)（图像像素坐标，连续值）处以直径 size 像素的圆形笔刷绘制。返回是否改变了掩膜。 */
export function paintDisk(mask: Uint8Array, w: number, h: number, fx: number, fy: number, size: number, value: 0 | 1): boolean {
  const r = size / 2;
  let changed = false;
  const set = (c: number, rr: number) => {
    if (c < 0 || rr < 0 || c >= w || rr >= h) return;
    const i = rr * w + c;
    if (mask[i] !== value) {
      mask[i] = value;
      changed = true;
    }
  };
  // 光标所在像素总是被绘制，保证 1 像素笔刷可用
  set(Math.floor(fx), Math.floor(fy));
  const r0 = Math.floor(fy - r), r1 = Math.ceil(fy + r);
  const c0 = Math.floor(fx - r), c1 = Math.ceil(fx + r);
  for (let rr = r0; rr <= r1; rr++) {
    for (let c = c0; c <= c1; c++) {
      const dx = c + 0.5 - fx, dy = rr + 0.5 - fy;
      if (dx * dx + dy * dy <= r * r) set(c, rr);
    }
  }
  return changed;
}

/** 沿线段插值绘制，避免快速移动时笔迹断开。 */
export function paintLine(mask: Uint8Array, w: number, h: number, x0: number, y0: number, x1: number, y1: number, size: number, value: 0 | 1): boolean {
  const dist = Math.hypot(x1 - x0, y1 - y0);
  const step = Math.max(0.25, size / 4);
  const n = Math.max(1, Math.ceil(dist / step));
  let changed = false;
  for (let i = 1; i <= n; i++) {
    const t = i / n;
    changed = paintDisk(mask, w, h, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, size, value) || changed;
  }
  return changed;
}

export function countOnes(m: Uint8Array): number {
  let n = 0;
  for (let i = 0; i < m.length; i++) n += m[i];
  return n;
}

/** Fill pixels whose centres lie inside a closed hand-drawn contour (even–odd winding). */
export function fillContour(mask:Uint8Array,width:number,height:number,points:{x:number;y:number}[]):boolean {
  if(points.length<3)return false;
  let minY=height,maxY=0,changed=false;
  for(const point of points){minY=Math.min(minY,point.y);maxY=Math.max(maxY,point.y);}
  for(let y=Math.max(0,Math.ceil(minY-.5));y<height && y+.5<maxY;y++){
    const cy=y+.5,crossings:number[]=[];
    for(let i=0,j=points.length-1;i<points.length;j=i++){
      const a=points[j],b=points[i];
      if((a.y>cy)!==(b.y>cy))crossings.push(a.x+(cy-a.y)*(b.x-a.x)/(b.y-a.y));
    }
    crossings.sort((a,b)=>a-b);
    for(let k=0;k+1<crossings.length;k+=2){
      const left=Math.max(0,Math.ceil(crossings[k]-.5)),right=Math.min(width,Math.ceil(crossings[k+1]-.5));
      for(let x=left;x<right;x++){const i=y*width+x;if(!mask[i]){mask[i]=1;changed=true;}}
    }
  }
  return changed;
}

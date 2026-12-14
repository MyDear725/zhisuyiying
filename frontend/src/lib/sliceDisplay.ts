import type { Orientation } from "./api";

// Native pixel edges -> display coordinates, in units of one column spacing.
// Keep the volume, slice indices and all annotation coordinates in native space.
export function sliceDisplay(plane:string|undefined, width:number, height:number, aspect=1) {
  const h=height*aspect;
  if(plane==="axial") {
    return {width,height:h,matrix:new DOMMatrix([-1,0,0,-aspect,width,h])};
  }
  if(plane==="sagittal") {
    // A quarter turn left exchanges the physical width and height.
    return {width:h,height:width,matrix:new DOMMatrix([0,-1,aspect,0,0,width])};
  }
  return {width,height:h,matrix:new DOMMatrix([1,0,0,aspect,0,0])};
}

export function displayOrientation(plane:string|undefined, edges?:Orientation) {
  if(!edges) return undefined;
  const {top,bottom,left,right}=edges;
  if(plane==="axial") return {top:bottom,bottom:top,left:right,right:left};
  if(plane==="sagittal") return {top:right,bottom:left,left:top,right:bottom};
  return edges;
}

// Use the same physical orientation for filmstrips, cover images and static previews.
export function prepareSliceCanvas(canvas:HTMLCanvasElement, layout:ReturnType<typeof sliceDisplay>, scale=1) {
  canvas.width=Math.max(1,Math.round(layout.width*scale));
  canvas.height=Math.max(1,Math.round(layout.height*scale));
  const ctx=canvas.getContext("2d")!;
  ctx.setTransform(new DOMMatrix().scaleSelf(canvas.width/layout.width,canvas.height/layout.height).multiplySelf(layout.matrix));
  return ctx;
}

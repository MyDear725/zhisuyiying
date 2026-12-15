// extract_slice already arranges pixels and masks in display order, matching
// orientation_labels (top/left: axial A/R, sagittal S/A, coronal S/R).
// Only account for row spacing here. Edits invert this same transform.
export function sliceDisplay(width:number, height:number, aspect=1) {
  return {width, height:height*aspect, matrix:new DOMMatrix([1,0,0,aspect,0,0])};
}

// Use the same physical orientation for filmstrips, cover images and static previews.
export function prepareSliceCanvas(canvas:HTMLCanvasElement, layout:ReturnType<typeof sliceDisplay>, scale=1) {
  canvas.width=Math.max(1,Math.round(layout.width*scale));
  canvas.height=Math.max(1,Math.round(layout.height*scale));
  const ctx=canvas.getContext("2d")!;
  ctx.setTransform(new DOMMatrix().scaleSelf(canvas.width/layout.width,canvas.height/layout.height).multiplySelf(layout.matrix));
  return ctx;
}

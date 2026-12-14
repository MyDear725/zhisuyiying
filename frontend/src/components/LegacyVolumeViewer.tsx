import { useCallback, type ReactNode } from "react";
import { api, type Orientation } from "../lib/api";
import { b64ToBytes } from "../lib/mask";
import { COLORS, type RGBA } from "../lib/render";
import type { Overlay } from "./SliceViewer";
import { VolumeViewer, type VolumeFrame, type VolumePlane } from "./VolumeViewer";

interface FrameResponse {
  case_id: string; gray: string; width: number; height: number; total: number;
  slice_index: number; orientation: Orientation; spacing: [number, number]; labels?: string; gt?: string;
}
export type DisplayLayer = "image"|"binary"|"classes"|"student_mask"|"gt_mask"|"gt_parts"|"error_map";
const colors: Partial<Record<DisplayLayer, Record<number, RGBA>>> = {
  binary: {1: COLORS.gt}, student_mask: {1: COLORS.student}, gt_mask: {1: COLORS.gt},
  gt_parts: {1: COLORS.anterior, 2: COLORS.posterior}, error_map: {1: COLORS.tp, 2: COLORS.fn, 3: COLORS.fp},
};

// [fixed, row, column] axes in the same RAS+ display convention as backend/app/imaging.py.
const axes:Record<VolumePlane,[number,number,number]> = {sagittal:[0,2,1],coronal:[1,2,0],axial:[2,1,0]};

function practiceOverlay(masks:Map<number,Uint8Array>, source:VolumePlane, view:VolumePlane, frame:FrameResponse):Overlay {
  const [fixed,row,col] = axes[view];
  const [sourceFixed,sourceRow,sourceCol] = axes[source];
  const shape = [0,0,0], xyz = [0,0,0];
  shape[fixed]=frame.total; shape[row]=frame.height; shape[col]=frame.width;
  xyz[fixed]=frame.slice_index;
  const pixels = new Uint8Array(frame.width*frame.height);
  for(let y=0;y<frame.height;y++) {
    xyz[row]=frame.height-1-y;
    for(let x=0;x<frame.width;x++) {
      xyz[col]=frame.width-1-x;
      const mask=masks.get(xyz[sourceFixed]);
      if (mask) {
        const sy=shape[sourceRow]-1-xyz[sourceRow], sx=shape[sourceCol]-1-xyz[sourceCol];
        pixels[y*frame.width+x]=mask[sy*shape[sourceCol]+sx];
      }
    }
  }
  return {labels:pixels,palette:{1:COLORS.student}};
}

interface Props {
  endpoint: string; plane: string; index?: number; children?: ReactNode;
  onSliceChange?: (index:number)=>void; navigationDisabled?: boolean;
  layer?: DisplayLayer; label?: number; labelTransparency?:number;
  palette?: Record<number, RGBA>; revision?: number; practiceMasks?: Map<number,Uint8Array>;
}

export default function LegacyVolumeViewer({endpoint, plane, index, children, onSliceChange, navigationDisabled, layer="binary",
  label, labelTransparency, palette, revision, practiceMasks}: Props) {
  const primary = plane as VolumePlane;
  // Parents can rebuild their palettes when a brush moves. Only a color change invalidates frames.
  const colorKey = JSON.stringify(palette);
  const loadFrame = useCallback(async (p:VolumePlane, i:number|undefined, signal:AbortSignal):Promise<VolumeFrame> => {
    const url = new URL(endpoint, window.location.origin);
    url.searchParams.set("plane",p);
    if(i != null) url.searchParams.set("slice_index",String(i));
    const frame = await api.get<FrameResponse>(url.pathname+url.search,signal);
    const overlays:Overlay[] = [];
    let currentMask:Uint8Array|undefined;
    if(frame.labels && layer!=="image") {
      const values = b64ToBytes(frame.labels);
      if(label!==undefined) currentMask=values.map(v=>Number(v===label));
      else overlays.push({labels:values,palette:colorKey ? JSON.parse(colorKey) : colors[layer] || {}});
    }
    if(practiceMasks) overlays.push(practiceOverlay(practiceMasks,primary,p,frame));
    if(frame.gt) overlays.push({labels:b64ToBytes(frame.gt),palette:{},contour:[{value:1,color:COLORS.gtLine}]});
    return {...frame,gray:{case_id:frame.case_id,width:frame.width,height:frame.height,data:b64ToBytes(frame.gray)},overlays,currentMask};
  },[endpoint,layer,label,colorKey,revision,practiceMasks,primary]);
  const position = index == null ? undefined : {[primary]: index};
  return <VolumeViewer volumeKey={endpoint.split("?")[0]} loadFrame={loadFrame}
    initialIndices={onSliceChange ? undefined : position} indices={onSliceChange ? position : undefined}
    onSlice={onSliceChange && ((p,i)=>{if (p===primary && i!==index) onSliceChange(i);})}
    activePlane={primary} activeContent={children} disableActivation={navigationDisabled} labelTransparency={labelTransparency} />;
}

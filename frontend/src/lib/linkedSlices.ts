import { createContext } from "react";

export const volumePlanes = ["axial", "sagittal", "coronal"] as const;
export type VolumePlane = typeof volumePlanes[number];
export type VolumePosition = Record<VolumePlane, number>;
export type PlaneIndices = Partial<VolumePosition>;

// Native display columns and rows from backend/app/imaging.py (both displayed in reverse order).
const displayAxes:Record<VolumePlane, [VolumePlane, VolumePlane]> = {
  axial:["sagittal","coronal"], sagittal:["coronal","axial"], coronal:["sagittal","axial"],
};

export function dimensions(plane:VolumePlane, total:number, width:number, height:number):VolumePosition {
  const [col,row] = displayAxes[plane];
  return {[plane]:total, [col]:width, [row]:height} as VolumePosition;
}
export function bounded(index:number,total:number) {
  return Math.max(0, Math.min(total-1, index));
}
export function positionFor(size:VolumePosition, known:PlaneIndices, anchor?:VolumePlane, index?:number):VolumePosition {
  const delta = anchor && index!=null && known[anchor]!=null ? index-known[anchor]! : 0;
  const at = (p:VolumePlane)=>bounded(p===anchor && index!=null ? index : (known[p] ?? Math.floor(size[p]/2))+delta,size[p]);
  return {sagittal:at("sagittal"),coronal:at("coronal"),axial:at("axial")};
}
export const LinkedSliceContext = createContext<{plane:VolumePlane; advance:(delta:number)=>void} | null>(null);

import { useState } from "react";

const transparencyKey = "zsyy.imaging.labelTransparency";

function readLabelTransparency() {
  try {
    const stored = localStorage.getItem(transparencyKey);
    const value = Number(stored);
    if (stored && Number.isInteger(value) && value >= 0 && value <= 100) return value;
  } catch { /* Storage may be unavailable. */ }
  return 50;
}

export function useLabelTransparency() {
  const [transparency,setTransparency]=useState(readLabelTransparency);
  function update(value:number) {
    setTransparency(value);
    try { localStorage.setItem(transparencyKey,String(value)); } catch { /* Session only. */ }
  }
  return [transparency,update] as const;
}

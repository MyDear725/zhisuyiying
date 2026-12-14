import { useState } from "react";
import { base, type FrameQuery } from "../lib/imaging";
import { SurfaceResult } from "./SampleSurface";

export function VolumeOverview({ query, revision }: { query: FrameQuery; revision: number }) {
  const [showLabels, setShowLabels] = useState(false);
  // These public samples are tight tissue crops. At the whole-volume preset
  // their cut faces obscure most of the surface.
  const cropped = query.task_id === "msd_task04_hippocampus" && query.case_id.startsWith("hippocampus_");
  const [level, setLevel] = useState(cropped ? 70 : 25);
  const source = showLabels && query.label_version_id != null ? "version" : "image";
  // Only changes to the volume or the displayed reconstruction need a new mesh.
  const params = new URLSearchParams({ task_id: query.task_id, case_id: query.case_id, source });
  if (source === "version") {
    params.set("label_version_id", String(query.label_version_id));
    params.set("view_revision", String(revision));
  } else {
    params.set("level", String(level));
  }

  return <>
    <header>
      <strong title="拖动旋转，滚轮缩放">3D 全景</strong>
      {query.label_version_id != null && <select aria-label="三维显示来源" value={source}
        onChange={e => setShowLabels(e.target.value === "version")}>
        <option value="image">原图</option>
        <option value="version">已保存标注</option>
      </select>}
    </header>
    <SurfaceResult key={source} url={base + "/imaging/surface?" + params} source={source} selected={null} />
    {source === "image" && <label className="volume-level" title="调整原图的三维表面灰度阈值">
      <span>阈值</span>
      <input type="range" aria-label="三维灰度阈值" min={0} max={100} step={1} value={level}
        aria-valuetext={level + "%"} onChange={e => setLevel(Number(e.target.value))} />
      <span>{level}%</span>
    </label>}
  </>;
}

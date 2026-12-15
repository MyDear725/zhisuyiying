import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, newRequestId } from "../lib/api";
import { base, message, type Catalog } from "../lib/imaging";
import {
  archiveUrl, bodyRegions, type BodyRegion, datasetPath, listResourceDatasets, privateBase, sampleUrl,
  type PrivateDataset, type PrivateSample,
} from "../lib/privateDatasets";
import { ErrorBox, useAsync } from "./common";
import "./PrivateDatasets.css";

type ClassRow = { key: string; value: string; name: string };
type FileRow = {
  age?: string;
  key: string; image: File; reference?: File;
  state: "ready" | "uploading" | "done" | "failed"; error?: string; result?: PrivateSample;
};
const accepts = ".nii,.nii.gz";
const stem = (file: File) => file.name.replace(/\.nii(?:\.gz)?$/i, "");
const sameFile = (a: File, b: File) => a.name === b.name && a.size === b.size && a.lastModified === b.lastModified;

export function PrivateImport({ initial, onCatalog }: { initial: string | null; onCatalog: (catalog: Catalog) => void }) {
  const datasets = useAsync(() => listResourceDatasets(true), []);
  const template = useAsync(() => api.get<{labels:Record<string,string>;ages:[number,number,string][]}>(privateBase+"/templates/ours"), []);
  const [preset, setPreset] = useState(false);
  const [selected, setSelected] = useState(initial || "");
  const [created, setCreated] = useState<PrivateDataset | null>(null);
  const [name, setName] = useState("");
  const [series, setSeries] = useState("MRI");
  const [region, setRegion] = useState<BodyRegion>("other");
  const [classes, setClasses] = useState<ClassRow[]>(() => [{ key: newRequestId(), value: "1", name: "" }]);
  const [rows, setRows] = useState<FileRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pairNote, setPairNote] = useState("");
  const request = useRef(newRequestId());
  const submitting = useRef(false);
  const existing = created ?? datasets.data?.datasets.find(d => d.task_id === selected);
  const pending = rows.filter(r => r.state !== "done");
  const useOurs = existing ? !!existing.ours_t1 : !selected && preset;
  const groupFor = (age?:string) => template.data?.ages.find(([lo,hi]) => lo<=Number(age) && Number(age)<=hi)?.[2];
  const validAge = (age?:string) => !!age && /^[0-9]{1,2}$/.test(age) && +age>=6 && +age<=24;

  function addImages(files: File[]) {
    const valid = files.filter(f => /\.nii(?:\.gz)?$/i.test(f.name));
    setError(valid.length === files.length ? "" : "请选择 .nii 或 .nii.gz 影像。");
    setRows(prev => [...prev, ...valid.filter(f => !prev.some(r => sameFile(r.image, f))).map(image =>
      ({ key: newRequestId(), image, state: "ready" as const }))]);
  }

  function pairFiles(files: File[]) {
    const candidates = new Map<string, File[]>();
    const unmatched: string[] = [];
    for (const file of files) {
      const referenceName = stem(file).toLowerCase();
      const keyOf = (name: string) => name.replace(/(?:_0000|[_-](?:seg|label|mask)s?)$/i, "");
      const exact = pending.filter(r => stem(r.image).toLowerCase() === referenceName);
      const matches = exact.length ? exact : pending.filter(r => keyOf(stem(r.image).toLowerCase()) === keyOf(referenceName));
      if (matches.length === 1) {
        const key = matches[0].key;
        candidates.set(key, [...(candidates.get(key) ?? []), file]);
      }
      else unmatched.push(file.name);
    }
    const assignments = new Map<string, File>();
    for (const [key, matches] of candidates) {
      if (matches.length === 1) assignments.set(key, matches[0]);
      else unmatched.push(...matches.map(file => file.name));
    }
    setRows(prev => prev.map(r => assignments.has(r.key) ? {
      ...r, reference: assignments.get(r.key), key: newRequestId(), state: "ready", error: undefined,
    } : r));
    setPairNote(`已匹配 ${assignments.size} 个参考标签。` +
      (unmatched.length ? "请逐例指定其余文件：" + unmatched.join("、") : ""));
  }

  function changeClass(key: string, patch: Partial<ClassRow>) {
    setClasses(prev => prev.map(row => row.key === key ? { ...row, ...patch } : row));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (submitting.current || !pending.length) return;
    setError("");
    if (selected && !existing) { setError("请重新选择一个可用的本机数据集。"); return; }
    const labels: Record<string, string> = {};
    if (useOurs && pending.some(row=>!validAge(row.age))) {
      setError("请逐例核对扫描时的月龄，填写 6–24 之间的整数。"); return;
    }
    if (!existing && useOurs) {
      if (!template.data || !name.trim()) {setError("请填写数据集名称并等待类别加载完成。");return;}
      Object.assign(labels, template.data.labels);
    } else if (!existing) {
      for (const row of classes) {
        const id = Number(row.value);
        if (!Number.isInteger(id) || id < 1 || id > 65535 || labels[id] || !row.name.trim()) {
          setError("每个类别都需要名称和唯一的 1–65535 整数编号。"); return;
        }
        labels[id] = row.name.trim();
      }
      if (!name.trim() || !classes.length) { setError("请填写数据集名称，并添加至少一个前景类别。"); return; }
    }
    submitting.current = true;
    setBusy(true);
    try {
      let target = existing;
      if (!target) {
        target = await api.post<PrivateDataset>(privateBase, { name: name.trim(), series: useOurs ? "T1" : series.trim() || "MRI",
          region: useOurs ? "head" : region, labels, request_id: request.current });
        setCreated(target);
      }
      for (const row of pending) {
        const update = (patch: Partial<FileRow>) => setRows(prev => prev.map(r => r.key === row.key ? { ...r, ...patch } : r));
        update({ state: "uploading", error: undefined });
        try {
          const form = new FormData();
          form.append("image", row.image);
          form.append("name", stem(row.image));
          form.append("request_id", row.key);
          if (target.ours_t1 && row.age) form.append("age_months", String(Number(row.age)));
          if (row.reference) form.append("reference", row.reference);
          const result = await api.form<PrivateSample>(datasetPath(target.task_id) + "/samples", form);
          update({ state: "done", result });
        } catch (err) { update({ state: "failed", error: message(err) }); }
      }
      onCatalog(await api.get<Catalog>(base + "/imaging/tasks"));
    } catch (err) { setError(message(err)); }
    finally { submitting.current = false; setBusy(false); }
  }

  return <div className="page guided-page imaging-page private-import-page">
    <div className="crumbs"><Link to="/annotation">影像标注工作台</Link><span>/</span>导入数据集</div>
    <header className="guided-heading imaging-title"><div><h1>导入数据集</h1>
      <p>将一批 NIfTI 影像保存到当前工作台的后端。参考标签可留空，稍后可从空白开始标注。</p></div></header>
    <form onSubmit={submit}>
      <fieldset className="panel private-form-panel" disabled={busy}>
        <legend>数据集与类别</legend>
        {datasets.error && <ErrorBox error={datasets.error} onRetry={datasets.reload} />}
        <label className="field">导入到<select value={created ? created.task_id : selected}
          disabled={!!created || rows.some(r => r.state === "done")} onChange={e => { setSelected(e.target.value); setError(""); }}>
          <option value="">新建数据集</option>
          {created && !datasets.data?.datasets.some(d => d.task_id === created.task_id) && <option value={created.task_id}>{created.name}</option>}
          {datasets.data?.datasets.map(d => <option key={d.task_id} value={d.task_id}>{d.name}</option>)}
        </select></label>
        {existing ? <div className="private-dictionary"><strong>{existing.name}</strong><span>{existing.series}</span>
          {Object.entries(existing.labels).map(([id, label]) => <span key={id}>{id} · {label}</span>)}</div> :
          !selected && <div onChange={() => { request.current = newRequestId(); }}>
            <div className="private-presets" role="group" aria-label="类别方案">
              <button className="btn" type="button" aria-pressed={!preset}
                onClick={()=>{setPreset(false);request.current=newRequestId();setError("");}}>自定义类别</button>
              <button className="btn" type="button" aria-pressed={preset} disabled={!template.data}
                onClick={()=>{setPreset(true);request.current=newRequestId();setError("");}}>Ours 婴幼儿脑 T1 · 26 类</button>
            </div>
            {template.error && <p role="alert">未加载到 Ours 预设，请确认已启动新版后端。<button type="button" className="btn" onClick={template.reload}>重新加载</button></p>}
            <div className="imaging-fields">
              <label className="field">数据集名称<input value={name} maxLength={100} required placeholder="如：婴儿脑 MRI 随访" onChange={e => setName(e.target.value)} /></label>
              <label className="field">身体部位<select disabled={preset} value={preset?"head":region} onChange={e=>setRegion(e.target.value as BodyRegion)}>
                {Object.entries(bodyRegions).map(([id,title])=><option key={id} value={id}>{title}</option>)}
              </select></label>
              <label className="field">影像序列<input readOnly={preset} value={preset?"T1":series} maxLength={100} required placeholder="如：T2 MRI" onChange={e => setSeries(e.target.value)} /></label>
            </div>
            {preset ? <details className="private-template-labels"><summary>已选 26 个前景类别 · 展开核对编号</summary>
              <div className="private-dictionary"><span>0 · 背景</span>
                {Object.entries(template.data?.labels ?? {}).map(([id,label])=><span key={id}>{id} · {label}</span>)}</div>
            </details> : <><p className="muted small">0 表示背景。其他编号应与配套标签文件中的体素值一致。</p>
            {classes.map((row, i) => <div className="private-class-row" key={row.key}>
              <label className="field">类别编号<input type="number" aria-label={`第 ${i + 1} 个类别编号`} value={row.value} min={1} max={65535} required onChange={e => changeClass(row.key, { value: e.target.value })} /></label>
              <label className="field">类别名称<input aria-label={`第 ${i + 1} 个类别名称`} value={row.name} required maxLength={100} placeholder="填写结构名称" onChange={e => changeClass(row.key, { name: e.target.value })} /></label>
              <button type="button" className="btn" disabled={classes.length === 1} aria-label={`移除第 ${i + 1} 个类别`} onClick={() => {
                request.current = newRequestId(); setClasses(prev => prev.filter(r => r.key !== row.key));
              }}>移除</button>
            </div>)}
            <button type="button" className="btn" disabled={classes.length >= 255} onClick={() => {
              request.current = newRequestId();
              const values = new Set(classes.map(r => Number(r.value)));
              let next = 1; while (values.has(next)) next++;
              setClasses(prev => [...prev, { key: newRequestId(), value: String(next), name: "" }]);
            }}>添加类别</button></>}
          </div>}
      </fieldset>
      <fieldset className="panel private-form-panel" disabled={busy}><legend>样本影像</legend>
        <div className="imaging-fields">
          <label className="field">选择多个 NIfTI 影像<input type="file" multiple accept={accepts} onChange={e => {
            addImages(Array.from(e.target.files ?? [])); e.target.value = "";
          }} /></label>
          <label className="field">批量匹配参考标签（可选）<input type="file" multiple accept={accepts} disabled={!pending.length} onChange={e => {
            pairFiles(Array.from(e.target.files ?? [])); e.target.value = "";
          }} /></label>
        </div>
        <p className="muted small">支持 .nii 和 .nii.gz。批量匹配按文件名识别配对，也可为单个样本选择参考标签。</p>
        {useOurs && <p className="private-age-note">只导入 T1 脑 MRI。请按扫描时的实际月龄逐例填写 6–24 之间的整数，系统会自动选择对应的权重。</p>}
        {pairNote && <p role="status">{pairNote}</p>}
        {rows.length > 0 && <ul className="private-file-list">{rows.map(row => <li key={row.key}>
          <div><strong>{row.image.name}</strong>
            {row.state === "uploading" && <small role="status">正在导入…</small>}
            {row.state === "failed" && <small role="alert" className="guide-error">{row.error}</small>}
            {row.state === "done" && <small>已导入{row.result?.age_months ? " · "+row.result.age_months+" 月龄 · "+row.result.weight_group : ""}{row.reference ? " · 含参考标签" : ""}</small>}
          </div>
          {row.result && existing ? <Link to={sampleUrl(existing.task_id, row.result)}>打开样本 →</Link> : <>
            {useOurs && <label className="private-age">扫描月龄
              <input type="number" inputMode="numeric" required min={6} max={24} step={1} placeholder="6–24"
                aria-label={row.image.name+" 扫描月龄"} value={row.age ?? ""}
                onChange={e=>{const age=e.currentTarget.value;setError("");
                  setRows(prev=>prev.map(r=>r.key===row.key?{...r,age,
                    key:r.state==="failed"?newRequestId():r.key,state:"ready",error:undefined}:r));}}/>
              <small>{validAge(row.age) ? groupFor(row.age) : row.age ? "请填 6–24" : "待填写"}</small>
            </label>}
            <label className="private-pair">参考标签 · {row.reference?.name ?? "未选择"}<input type="file" accept={accepts}
              aria-label={`为 ${row.image.name} 选择参考标签`} onChange={e => {
                const file = e.target.files?.[0]; if (file) setRows(prev => prev.map(r => r.key === row.key ?
                  { ...r, key: newRequestId(), reference: file, state: "ready", error: undefined } : r));
              }} /></label>
            {row.reference && <button type="button" className="btn" onClick={() => setRows(prev => prev.map(r => r.key === row.key ?
              { ...r, key: newRequestId(), reference: undefined, state: "ready", error: undefined } : r))}>取消配对</button>}
            <button type="button" className="btn" aria-label={`移除 ${row.image.name}`} onClick={() => setRows(prev => prev.filter(r => r.key !== row.key))}>移除</button>
          </>}
        </li>)}</ul>}
      </fieldset>
      {error && <p role="alert" className="guide-error">{error}</p>}
      <div className="private-form-actions">
        <button className="btn btn-primary" disabled={busy || !pending.length || (!!selected && !existing)}>
          {busy ? "正在导入…" : rows.some(r => r.state === "failed") ? `重试剩余 ${pending.length} 个样本` : `导入${pending.length ? " " + pending.length + " 个样本" : "样本"}`}</button>
        {existing && !busy && <Link className="btn" to={archiveUrl(existing.task_id)}>查看数据集</Link>}
        {!!rows.length && <span role="status">已导入 {rows.filter(r => r.state === "done").length} / {rows.length}</span>}
      </div>
    </form>
  </div>;
}

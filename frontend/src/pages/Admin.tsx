import { workspaceFetch } from "../lib/api";
// 教师 / 题库管理（本地演示角色，非生产级权限）
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { SliceViewer, type SliceViewerHandle, type Tool } from "../components/SliceViewer";
import LegacyVolumeViewer from "../components/LegacyVolumeViewer";
import { ErrorBox, Loading, ModeTag, fmtDice, fmtTime, useAsync } from "../components/common";
import { api, getRole, setRole, type DatasetsResponse, type ExerciseItem, type LabelInfo, type SlicePayload } from "../lib/api";
import { b64ToBytes, bytesToB64 } from "../lib/mask";
import { COLORS, defaultWL } from "../lib/render";

type AdminExercise = ExerciseItem & { answer_label: LabelInfo; teaching_note: string; instructions: string; target_slices: number[] };
type LabelRow = LabelInfo & { reviews: { action: string; actor: string; note: string; at: string }[]; used_by_exercises: number[] };

const TABS = [["datasets", "数据集"], ["import", "数据导入状态"], ["exercises", "题目管理"], ["labels", "标签与候选审核"], ["stats", "练习统计"]] as const;

export default function Admin() {
  const [params, setParams] = useSearchParams();
  type TabKey = (typeof TABS)[number][0];
  const tab: TabKey = (TABS.find(([k]) => k === params.get("tab"))?.[0]) ?? "exercises";
  const setTab = (k: TabKey) => setParams({ tab: k }, { replace: true });
  const [role, setR] = useState(getRole());
  useEffect(() => {
    const h = () => setR(getRole());
    window.addEventListener("zsyy-role", h);
    return () => window.removeEventListener("zsyy-role", h);
  }, []);
  if (role !== "teacher") {
    return (
      <div className="page">
        <h1>教师 / 题库管理</h1>
        <div className="panel">
          <p>该页面需要教师演示角色。</p>
          <button className="btn btn-primary" onClick={() => setRole("teacher")} data-testid="become-teacher">切换为教师角色</button>
          <p className="muted small">说明：角色切换仅用于本地演示，不是生产级权限控制。</p>
        </div>
      </div>
    );
  }
  return (
    <div className="page admin">
      <div className="page-head">
        <span className="eyebrow">Teacher console</span>
        <h1>教师 / 题库管理</h1>
      </div>
      <p className="role-warning">当前为演示教师角色：可查看所有题目的标准轮廓。角色切换不是生产级权限控制，请勿在真实考试中使用。</p>
      <div className="seg tabs" role="tablist">
        {TABS.map(([k, zh]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)} role="tab" aria-selected={tab === k}>{zh}</button>)}
      </div>
      {tab === "datasets" && <Datasets />}
      {tab === "import" && <ImportStatus />}
      {tab === "exercises" && <Exercises />}
      {tab === "labels" && <Labels />}
      {tab === "stats" && <Stats />}
    </div>
  );
}

const SPEC_TEMPLATE = {
  id: "my_dataset",
  format: "nifti_folder",
  dataset: {
    name: "我的数据集", local_dir: "/path/to/dataset（包含 imagesTr/ 与 labelsTr/）", allowed_label_values: [0, 1],
    label_names: { "0": "背景", "1": "目标结构" }, modality: "MRI", license: "请注明数据许可",
  },
  training_target: { id: "target", name: "目标结构", foreground_labels: [1] },
  plane: "axial",
};

function Datasets() {
  const { data, error, loading, reload } = useAsync(() => api.get<DatasetsResponse>("/api/datasets"), []);
  const [text, setText] = useState(JSON.stringify(SPEC_TEMPLATE, null, 2));
  const [meta, setMeta] = useState({ region: "abdomen", organ: "", organ_en: "", accent: "#84A59D" });
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const submit = async () => {
    setMsg(null);
    let spec: unknown;
    try { spec = JSON.parse(text); } catch (e) { setMsg({ ok: false, text: `JSON 格式错误：${(e as Error).message}` }); return; }
    try {
      const r = await api.post<{ id: string; install_command: string }>("/api/admin/datasets", { spec, ...meta, organ: meta.organ || undefined, organ_en: meta.organ_en || undefined });
      setMsg({ ok: true, text: `已注册 ${r.id}。在服务器上运行：${r.install_command}` });
      reload();
    } catch (e) { setMsg({ ok: false, text: (e as Error).message }); }
  };
  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  return (
    <>
      <div className="panel" data-testid="datasets-table">
        <h3>数据集目录（{data!.datasets.length}）</h3>
        <p className="muted small">已接入的数据集可在题库与参考库中按部位筛选；“配置就绪”的数据集运行表中的命令即可下载并导入。导入会在 <span className="mono">data/raw/&lt;编号&gt;</span> 与 <span className="mono">data/derived/&lt;编号&gt;</span> 下单独存放，不影响其他数据集。</p>
        <div className="table-wrap"><table className="table">
          <thead><tr><th>部位</th><th>数据集</th><th>成像</th><th>状态</th><th>本机</th><th>导入命令</th></tr></thead>
          <tbody>
            {data!.datasets.map((d) => (
              <tr key={d.id}>
                <td><i className="dot" style={{ background: d.accent }} />{d.organ} <span className="muted small">{d.organ_en}</span></td>
                <td>{d.name}<div className="muted small mono">{d.id}{d.source === "registered" ? " · 教师注册" : ""}</div></td>
                <td>{d.modality}</td>
                <td><span className={`status-pill st-${d.status}`}>{d.status_zh}</span></td>
                <td>{d.status === "installed" ? `${d.n_cases} 例 · ${d.n_exercises} 题` : "—"}</td>
                <td>{d.install_command ? <code className="mono small">{d.install_command}</code> : d.status === "installed" ? "—" : <span className="muted small">需编写导入配置</span>}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
        <p className="muted small">已注册的格式适配器：{data!.adapters.map((a) => `${a.format}（${a.description}）`).join("；")}。新格式可在 <span className="mono">backend/app/adapters.py</span> 中继承 DatasetAdapter 并 register_adapter()。</p>
      </div>
      <div className="panel">
        <h3>注册新数据集</h3>
        <p className="muted small">填写导入配置（JSON，结构同 <span className="mono">config/dataset_config.json</span>，缺省字段使用通用默认值）。注册只保存并校验配置，不会下载或读取数据；导入需在服务器上运行命令。请只接入你有权用于教学的数据，并注明许可。</p>
        <div className="reg-grid">
          <label className="field">身体区域
            <select value={meta.region} onChange={(e) => setMeta({ ...meta, region: e.target.value })}>
              {data!.regions.filter((r) => r.id !== "other").map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </label>
          <label className="field">部位名称<input type="text" value={meta.organ} onChange={(e) => setMeta({ ...meta, organ: e.target.value })} placeholder="如：肾脏" /></label>
          <label className="field">英文名<input type="text" value={meta.organ_en} onChange={(e) => setMeta({ ...meta, organ_en: e.target.value })} placeholder="Kidney" /></label>
          <label className="field">主题色<input type="text" value={meta.accent} onChange={(e) => setMeta({ ...meta, accent: e.target.value })} /></label>
        </div>
        <label className="field">导入配置 JSON
          <textarea className="mono" rows={14} value={text} onChange={(e) => setText(e.target.value)} data-testid="spec-input" />
        </label>
        <div className="tool-row">
          <button className="btn btn-primary" onClick={submit} data-testid="register-dataset">校验并注册</button>
          <button className="btn" onClick={() => setText(JSON.stringify(SPEC_TEMPLATE, null, 2))}>恢复模板</button>
        </div>
        {msg && <p className={msg.ok ? "notice" : "state state-error"} role="status" data-testid="register-msg">{msg.text}</p>}
      </div>
    </>
  );
}

function ImportStatus() {
  const [params, setParams] = useSearchParams();
  const dataset = params.get("dataset");
  const dsl = useAsync(() => api.get<DatasetsResponse>("/api/datasets"), []);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const { data, error, loading } = useAsync(() => api.get<any>(`/api/admin/import-status${dataset ? `?dataset=${encodeURIComponent(dataset)}` : ""}`), [dataset]);
  const installed = (dsl.data?.datasets ?? []).filter((d) => d.status === "installed");
  const picker = installed.length > 1 && (
    <div className="seg dataset-seg" role="tablist" aria-label="数据集">
      {installed.map((d) => (
        <button key={d.id} className={(dataset ?? dsl.data!.default) === d.id ? "on" : ""} role="tab"
          onClick={() => { const p = new URLSearchParams(params); p.set("dataset", d.id); setParams(p, { replace: true }); }}>
          <i className="dot" style={{ background: d.accent }} />{d.organ}
        </button>
      ))}
    </div>
  );
  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  const r = data.report;
  if (!r) return <>{picker}<ErrorBox error="尚未导入数据，请运行 scripts/init_data.py" /></>;
  const v = r.validation;
  return (
    <div className="panel" data-testid="import-status">
      {picker}
      <h3>{r.dataset} · 最近一次导入：{fmtTime(r.finished_at)}（耗时 {r.elapsed_s}s）</h3>
      <table className="table kv"><tbody>
        <tr><th>数据包</th><td>{r.archive_source}<br />{r.archive_sha256 && <span className="small mono">SHA-256 {r.archive_sha256}</span>}（{r.archive_sha256_matches_expected ? "与记录一致" : "与记录不一致或未记录"}）</td></tr>
        {r.dataset_json && <tr><th>dataset.json</th><td>{r.dataset_json.name} · {r.dataset_json.description} · 许可 {r.dataset_json.licence} · 标签 {JSON.stringify(r.dataset_json.labels)}</td></tr>}
        <tr><th>文件数</th><td>imagesTr {r.file_counts.imagesTr} · labelsTr {r.file_counts.labelsTr} · imagesTs {r.file_counts.imagesTs}（{r.imagesTs_usage}）</td></tr>
        <tr><th>配对校验</th><td>有效 {v.valid_pairs} 对，排除 {v.excluded_count} 对{v.excluded.length > 0 && `：${v.excluded.join("；")}`}</td></tr>
        <tr><th>方向</th><td>原始轴编码 {JSON.stringify(v.orig_axcodes)} → 规范化 {JSON.stringify(v.canonical_axcodes)}；间距 {JSON.stringify(v.spacing_mm)} mm；尺寸范围 {v.shape_range.min.join("×")} ~ {v.shape_range.max.join("×")}</td></tr>
        <tr><th>方向一致性</th><td>{v.orientation_label_check.rule}：一致 {v.orientation_label_check.consistent}，不一致 {v.orientation_label_check.inconsistent}</td></tr>
        <tr><th>仿射说明</th><td>{v.affine_note}</td></tr>
        <tr><th>解压时排除</th><td>{r.extraction?.skipped_count ?? 0} 个：{(r.extraction?.skipped ?? []).slice(0, 4).map((s: { member: string; reason: string }) => `${s.member}（${s.reason}）`).join("；")}{(r.extraction?.skipped_count ?? 0) > 4 && " …"}</td></tr>
        <tr><th>分组</th><td>{JSON.stringify(r.split.counts)} · {r.split.note}</td></tr>
        <tr><th>切片</th><td>{r.plane}：共 {r.slices.total} 张，合格 {r.slices.qualifying} 张，目标 {r.slices.targets} 张。规则：面积 ≥ {r.slices.rule.min_area_px} 像素且 ≥ 最大面积 × {r.slices.rule.min_fraction_of_max}，每例 {r.slices.rule.targets_per_case} 张，间隔 ≥ {r.slices.rule.min_target_spacing}</td></tr>
        <tr><th>题目</th><td>共 {r.exercises.total}（本次新建 {r.exercises.created}）</td></tr>
        <tr><th>检索索引</th><td>{r.retrieval_index.method_id} · {r.retrieval_index.n_entries} 条 · 维度 {r.retrieval_index.feature_dim} · 来源 {r.retrieval_index.source_split} · 使用标签：{String(r.retrieval_index.uses_labels)}</td></tr>
        <tr><th>检索自检</th><td>{r.retrieval_sanity.description}：Top-1 迁移 Dice {r.retrieval_sanity.top1_transfer_dice_mean} vs 随机 {r.retrieval_sanity.random_transfer_dice_mean}（{r.retrieval_sanity.n_queries} 个查询）</td></tr>
      </tbody></table>
      <h3>数据库计数</h3>
      <pre className="mono small">{JSON.stringify(data.db_counts, null, 1)}</pre>
    </div>
  );
}

function Exercises() {
  const { data, error, loading, reload } = useAsync(() => api.get<AdminExercise[]>("/api/admin/exercises"), []);
  const [open, setOpen] = useState<number | null>(null);
  const [mode, setMode] = useState("all");
  const [msg, setMsg] = useState<string | null>(null);
  const patch = async (id: number, body: Record<string, unknown>) => {
    try {
      await api.patch(`/api/admin/exercises/${id}`, body);
      setMsg(`题目 ${id} 已更新`);
      reload();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  if (loading && !data) return <Loading />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const list = (data ?? []).filter((e) => mode === "all" || e.mode === mode);
  return (
    <div className="panel">
      <div className="seg"><button className={mode === "all" ? "on" : ""} onClick={() => setMode("all")}>全部</button><button className={mode === "practice" ? "on" : ""} onClick={() => setMode("practice")}>练习</button><button className={mode === "exam" ? "on" : ""} onClick={() => setMode("exam")}>测验</button></div>
      {msg && <p className="notice">{msg}</p>}
      <div className="table-wrap">
        <table className="table" data-testid="admin-exercises">
          <thead><tr><th>ID</th><th>病例</th><th>类型</th><th>状态</th><th>答案标签</th><th>作答</th><th>操作</th></tr></thead>
          <tbody>
            {list.map((e) => (
              <ExerciseRow key={e.id} e={e} open={open === e.id} onToggle={() => setOpen(open === e.id ? null : e.id)} patch={patch} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ExerciseRow({ e, open, onToggle, patch }: { e: AdminExercise; open: boolean; onToggle: () => void; patch: (id: number, b: Record<string, unknown>) => void }) {
  const [note, setNote] = useState(e.teaching_note);
  const [instr, setInstr] = useState(e.instructions);
  const [labels, setLabels] = useState<LabelRow[] | null>(null);
  const [previewSlice, setPreviewSlice] = useState(e.target_slices[0]);
  useEffect(() => {
    if (open) api.get<LabelRow[]>(`/api/admin/cases/${e.case_id}/labels`).then(setLabels);
  }, [open, e.case_id, e.answer_label.id]);
  const eligible = (labels ?? []).filter((l) => (l.source === "dataset_gt" && l.review_status === "verified") || (l.source === "reviewed_label" && l.review_status === "approved"));
  return (
    <>
      <tr>
        <td>{e.id}</td><td>{e.case_id}</td><td><ModeTag mode={e.mode} /></td>
        <td><span className={`tag ${e.status === "published" ? "tag-ok" : "tag-warn"}`}>{{ published: "已发布", disabled: "已停用", draft: "草稿" }[e.status]}</span></td>
        <td>{e.answer_label.source_zh} v{e.answer_label.version}</td>
        <td>{e.submitted}</td>
        <td className="actions">
          {e.status === "published"
            ? <button className="btn btn-small" onClick={() => patch(e.id, { status: "disabled" })}>停用</button>
            : <button className="btn btn-small btn-primary" onClick={() => patch(e.id, { status: "published" })}>发布</button>}
          <button className="btn btn-small" onClick={onToggle} data-testid={`edit-ex-${e.id}`}>{open ? "收起" : "查看/编辑"}</button>
        </td>
      </tr>
      {open && (
        <tr className="detail-row"><td colSpan={7}>
          <div className="target-chips">{e.target_slices.map(t =>
            <button key={t} className={t===previewSlice ? "chip chip-active" : "chip"} onClick={()=>setPreviewSlice(t)}>目标切片 {t+1}</button>
          )}</div>
          <LegacyVolumeViewer key={e.answer_label.id} endpoint={`/api/admin/labels/${e.answer_label.id}/frames`} plane={e.plane} index={previewSlice} onSliceChange={setPreviewSlice} />
          <label className="field">题目说明<textarea value={instr} onChange={(ev) => setInstr(ev.target.value)} rows={3} /></label>
          <label className="field">教学说明（学生使用“提示三”时显示）<textarea value={note} onChange={(ev) => setNote(ev.target.value)} rows={6} data-testid="teaching-note-input" /></label>
          <div className="tool-row">
            <button className="btn btn-primary" onClick={() => patch(e.id, { teaching_note: note, instructions: instr })} data-testid="save-note">保存说明</button>
            {labels && (
              <label className="inline">评分答案：
                <select value={e.answer_label.id} onChange={(ev) => patch(e.id, { answer_label_version_id: Number(ev.target.value) })}>
                  {eligible.map((l) => <option key={l.id} value={l.id}>#{l.id} {l.source_zh} v{l.version}</option>)}
                </select>
              </label>
            )}
          </div>
          <p className="muted small">只有“已核验的数据集标注”或“教师复核确认标注”可以作为评分答案；未经复核的候选标注不会出现在此列表中。</p>
        </td></tr>
      )}
    </>
  );
}

function Labels() {
  const [params] = useSearchParams();
  const [caseId, setCaseId] = useState("");
  const [input, setInput] = useState("");
  const [labels, setLabels] = useState<LabelRow[] | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const [method, setMethod] = useState("external_model");
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const services = useAsync(() => api.get<any[]>("/api/admin/segmentation/services"), []);
  const exs = useAsync(() => api.get<AdminExercise[]>("/api/admin/exercises"), []);

  const load = async (cid: string) => {
    setMsg(null);
    try {
      const l = await api.get<LabelRow[]>(`/api/admin/cases/${cid}/labels`);
      setLabels(l);
      setCaseId(cid);
      setSel((s) => (s && l.some((x) => x.id === s) ? s : l[l.length - 1]?.id ?? null));
    } catch (e) {
      setMsg((e as Error).message);
      setLabels(null);
    }
  };
  useEffect(() => {
    const cid = params.get("case");
    if (cid) {
      setInput(cid);
      const lid = Number(params.get("label"));
      if (lid) setSel(lid);
      void load(cid);
    }
    // Link from workflow selects a concrete case and version.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params]);
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      const r = await fn();
      setMsg(ok);
      await load(caseId);
      if (r && typeof r === "object" && "id" in r) setSel((r as LabelInfo).id);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const doImport = () => {
    const f = fileRef.current?.files?.[0];
    if (!f) { setMsg("请选择 .nii.gz 文件"); return; }
    const fd = new FormData();
    fd.append("file", f);
    fd.append("method", method);
    act(() => api.form(`/api/admin/cases/${caseId}/candidates/import`, fd), "候选标签已导入（待复核）");
  };
  const current = labels?.find((l) => l.id === sel) ?? null;
  const ex = exs.data?.find((e) => e.case_id === caseId);

  return (
    <div className="panel">
      <h3>自动勾画服务</h3>
      <ul className="list small">{services.data?.map((s) => <li key={s.method_id}><strong>{s.name}</strong>（{s.available ? "可用" : "未接入"}）：{s.description}</li>)}</ul>
      <div className="tool-row">
        <input list="case-ids" value={input} onChange={(e) => setInput(e.target.value)} placeholder="病例编号，如 hippocampus_001" aria-label="病例编号" />
        <datalist id="case-ids">{exs.data?.map((e) => <option key={e.id} value={e.case_id} />)}</datalist>
        <button className="btn" onClick={() => load(input.trim())} data-testid="load-case">载入病例标签</button>
      </div>
      {msg && <p className="notice" role="status">{msg}</p>}
      {labels && (
        <>
          <h3>{caseId} 的标签版本 {ex && <span className="muted small">（题目 #{ex.id} 当前答案：#{ex.answer_label.id}）</span>}</h3>
          <div className="table-wrap">
            <table className="table" data-testid="label-table">
              <thead><tr><th>ID</th><th>来源</th><th>版本</th><th>审核状态</th><th>方法</th><th>创建</th><th>用作答案</th></tr></thead>
              <tbody>
                {labels.map((l) => (
                  <tr key={l.id} className={l.id === sel ? "row-sel" : ""} onClick={() => setSel(l.id)}>
                    <td>#{l.id}</td><td><span className={`tag src-${l.source}`}>{l.source_zh}</span></td><td>v{l.version}</td>
                    <td>{l.review_status_zh}</td><td className="small mono">{l.method}</td><td className="small">{fmtTime(l.created_at)}</td>
                    <td>{l.used_by_exercises.length ? `题目 ${l.used_by_exercises.join(",")}` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="tool-row">
            <button className="btn" disabled={busy} onClick={() => act(() => api.post(`/api/admin/cases/${caseId}/candidates/generate`), "已生成候选标签（检索标签迁移基线，待复核）")} data-testid="gen-candidate">{busy ? "处理中…" : "生成候选（检索标签迁移基线）"}</button>
            <input type="file" ref={fileRef} accept=".nii,.nii.gz" aria-label="候选标签文件" />
            <input value={method} onChange={(e) => setMethod(e.target.value)} aria-label="候选来源方法" style={{ width: 140 }} />
            <button className="btn" disabled={busy} onClick={doImport}>导入候选 .nii.gz</button>
          </div>
          {current && <LabelEditor key={current.id} label={current} exercise={ex} busy={busy}
            onApprove={(note) => act(() => api.post(`/api/admin/labels/${current.id}/approve`, { note }), "已确认，生成复核标注版本")}
            onReject={(note) => act(() => api.post(`/api/admin/labels/${current.id}/reject`, { note }), "已驳回")}
            onSetAnswer={(lvId) => ex && act(() => api.patch(`/api/admin/exercises/${ex.id}`, { answer_label_version_id: lvId }), `已设为题目 #${ex.id} 的评分答案`)}
            onSaved={() => setMsg("切片修改已保存")} />}
        </>
      )}
    </div>
  );
}

interface LabelSlice extends SlicePayload { total_slices:number; mask: string; dataset_gt_mask?: string; dice_vs_dataset_gt?: number; label: LabelInfo }

function LabelEditor({ label, exercise, busy, onApprove, onReject, onSetAnswer, onSaved }: {
  label: LabelRow; exercise?: AdminExercise; busy: boolean;
  onApprove: (n: string) => void; onReject: (n: string) => void; onSetAnswer: (id: number) => void; onSaved: () => void;
}) {
  const [idx, setIdx] = useState<number>(exercise?.target_slices[0] ?? 0);
  const [sl, setSl] = useState<LabelSlice | null>(null);
  const [mask, setMask] = useState<Uint8Array | null>(null);
  const [ver, setVer] = useState(0);
  const [tool, setTool] = useState<Tool>("brush");
  const [brush, setBrush] = useState(2);
  const [dirty, setDirty] = useState(false);
  const [note, setNote] = useState("");
  const [showGt, setShowGt] = useState(false);
  const [evaluation, setEvaluation] = useState<{ dice: number; iou: number; note: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const viewer = useRef<SliceViewerHandle>(null);
  const editable = label.source === "auto_candidate" && label.review_status === "pending";
  const currentSlice = sl?.slice_index === idx ? sl : null;
  const navigationDisabled = dirty || saving || busy;
  const changeSlice = (next:number) => {
    if (navigationDisabled || !Number.isInteger(next)) return;
    setIdx(Math.max(0, sl ? Math.min(sl.total_slices-1, next) : next));
  };

  useEffect(() => {
    let active = true;
    api.get<LabelSlice>(`/api/admin/labels/${label.id}/slices/${idx}?include_gt=${showGt}`).then((s) => {
      if (!active) return;
      setSl(s);
      setMask(b64ToBytes(s.mask));
      setDirty(false);
      setVer((v) => v + 1);
      setErr(null);
    }).catch((e) => { if (active) { setSl(null); setMask(null); setErr((e as Error).message); } });
    return () => { active = false; };
  }, [label.id, idx, showGt]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (dirty) { event.preventDefault(); event.returnValue = ""; } };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const wl = useMemo(() => (sl ? defaultWL(sl) : { window: 1, level: 0 }), [sl]);
  const overlays = useMemo(() => (sl?.dataset_gt_mask && showGt && label.source !== "dataset_gt"
    ? [{ labels: b64ToBytes(sl.dataset_gt_mask), palette: {}, contour: [{ value: 1, color: COLORS.gtLine }] }] : []), [sl, showGt, label.source]);

  const saveSlice = async () => {
    if (!mask || !currentSlice) return;
    setSaving(true); setErr(null);
    try {
      await api.put(`/api/admin/labels/${label.id}/slices/${idx}`, { height: currentSlice.height, width: currentSlice.width, mask: bytesToB64(mask) });
      setDirty(false); setEvaluation(null); onSaved();
      setSl(await api.get<LabelSlice>(`/api/admin/labels/${label.id}/slices/${idx}?include_gt=${showGt}`));
    } catch (e) { setErr((e as Error).message); }
    finally { setSaving(false); }
  };
  const download = async () => {
    setErr(null);
    try {
      const response = await workspaceFetch(`/api/admin/labels/${label.id}/export`, { headers: { "X-Demo-Role": "teacher" } });
      if (!response.ok) { const data = await response.json(); throw new Error(data.detail ?? "导出失败"); }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a"); link.href = url; link.download = `annotation-${label.id}.zip`; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setErr((e as Error).message); }
  };
  const eligible = (label.source === "dataset_gt" && label.review_status === "verified") || (label.source === "reviewed_label" && label.review_status === "approved");

  return (
    <div className="label-editor" data-testid="label-editor">
      <h3>#{label.id} {label.source_zh} v{label.version} · {label.review_status_zh}</h3>
      <p className="small muted">{label.notes}</p>
      <div className="tool-row">
        <label className="inline">切片 x =
          <input type="number" min={0} max={sl ? sl.total_slices-1 : undefined} value={idx} disabled={navigationDisabled} onChange={(e) => changeSlice(Number(e.target.value))} style={{ width: 70 }} />
        </label>
        {exercise?.target_slices.map((t) => <button key={t} disabled={navigationDisabled} className={`chip ${t === idx ? "chip-active" : ""}`} onClick={() => changeSlice(t)}>★ x={t}</button>)}
        {showGt && sl?.dice_vs_dataset_gt !== undefined && label.source !== "dataset_gt" && <span className="small">本切片与数据集标注 Dice：<strong>{fmtDice(sl.dice_vs_dataset_gt)}</strong></span>}
        <label className="check"><input type="checkbox" checked={showGt} disabled={dirty || saving} onChange={(e) => setShowGt(e.target.checked)} /> 对照数据集标注轮廓（黄）</label>
      </div>
      {err && <ErrorBox error={err} />}
      <div className="tool-row">
        <button className="btn" disabled={dirty || saving || busy} onClick={download}>导出三维 NIfTI + 来源记录</button>
        {label.source !== "dataset_gt" && <button className="btn" disabled={dirty || saving || busy} onClick={() => { setErr(null); api.get<{ dice: number; iou: number; note: string }>(`/api/admin/labels/${label.id}/evaluation`).then(setEvaluation).catch(e => setErr(e.message)); }}>独立验证整例 Dice / IoU</button>}
      </div>
      {evaluation && <p className="notice">整例 Dice：{fmtDice(evaluation.dice)} · IoU：{fmtDice(evaluation.iou)}。{evaluation.note}</p>}
      <div className="editor-grid">
        <LegacyVolumeViewer endpoint={`/api/admin/labels/${label.id}/frames?include_gt=${showGt && label.source!=="dataset_gt"}`} plane={sl?.plane || exercise?.plane || "sagittal"} index={idx}
          onSliceChange={changeSlice} navigationDisabled={navigationDisabled || !sl} revision={sl ? ver : -1}>
        <SliceViewer ref={viewer} image={currentSlice} wl={wl} mask={mask} maskVersion={ver} showMask editable={editable && !!currentSlice && !saving && !busy} tool={tool} brushSize={brush}
          overlays={overlays} orientation={sl?.orientation} maskFill={[220, 40, 160, 110]} maskLine="#ff4fc3"
          onStrokeEnd={(c) => { if (c) { setDirty(true); setVer((v) => v + 1); } }}
          label={editable ? "候选标签（可编辑，品红）" : "标签预览（只读）"} className="editor-viewer" />
        </LegacyVolumeViewer>
        <div>
          {editable ? (
            <>
              <div className="tool-row">
                <button className={`btn ${tool === "brush" ? "btn-on" : ""}`} onClick={() => setTool("brush")}>画笔</button>
                <button className={`btn ${tool === "eraser" ? "btn-on" : ""}`} onClick={() => setTool("eraser")}>橡皮擦</button>
                <button className={`btn ${tool === "pan" ? "btn-on" : ""}`} onClick={() => setTool("pan")}>平移</button>
              </div>
              <label className="field">笔刷 {brush} 像素<input type="range" min={1} max={8} value={brush} onChange={(e) => setBrush(Number(e.target.value))} /></label>
              <button className="btn" disabled={!dirty || saving || busy} onClick={saveSlice}>{saving ? "保存中…" : "保存本切片修改"}</button>
              <label className="field">复核意见<textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></label>
              <div className="tool-row">
                <button className="btn btn-primary" disabled={busy || dirty || saving} onClick={() => onApprove(note)} data-testid="approve">确认（生成复核版本）</button>
                <button className="btn" disabled={busy || dirty || saving} onClick={() => onReject(note)}>驳回</button>
              </div>
              {dirty && <p className="small warn-text">请先保存切片修改再确认。</p>}
              <p className="muted small">候选标签在确认前不能作为评分答案。确认后会生成新的“复核确认标注”版本，原候选保留以便追溯。</p>
            </>
          ) : (
            <p className="muted small">{label.source === "dataset_gt" ? "数据集原始标注为只读。" : "该标签已审核，不能再修改。"}</p>
          )}
          {eligible && exercise && exercise.answer_label.id !== label.id && (
            <button className="btn" disabled={busy} onClick={() => onSetAnswer(label.id)} data-testid="set-answer">设为题目 #{exercise.id} 的评分答案</button>
          )}
          <h4>审核记录</h4>
          <ul className="list small">{label.reviews.map((r, i) => <li key={i}>{fmtTime(r.at)} · {r.action} · {r.note}</li>)}{label.reviews.length === 0 && <li className="muted">无</li>}</ul>
        </div>
      </div>
    </div>
  );
}

function Stats() {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const { data, error, loading } = useAsync(() => api.get<any>("/api/admin/stats"), []);
  if (loading) return <Loading />;
  if (error) return <ErrorBox error={error} />;
  return (
    <div className="panel">
      <p>已提交作答 {data.total_submitted} 次 · 平均 Dice {fmtDice(data.mean_dice)} · 提示使用：{[1, 2, 3].map((l) => `提示${"一二三"[l - 1]} ${data.hint_usage_by_level[l] ?? 0} 次`).join("，")}</p>
      <p className="muted small">{data.note}</p>
      {data.per_exercise.length === 0 ? <p className="muted">暂无作答记录。</p> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>题目</th><th>类型</th><th>提交次数</th><th>平均 Dice</th><th>最低</th><th>最高</th><th>辅助作答</th></tr></thead>
          {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
          <tbody>{data.per_exercise.map((p: any) => <tr key={p.id}><td>{p.title}</td><td><ModeTag mode={p.mode} /></td><td>{p.attempts}</td><td>{fmtDice(p.mean_dice)}</td><td>{fmtDice(p.min_dice)}</td><td>{fmtDice(p.max_dice)}</td><td>{p.assisted}</td></tr>)}</tbody>
        </table></div>
      )}
    </div>
  );
}

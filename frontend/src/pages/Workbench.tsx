// 训练工作台：观察真实 MRI 切片、勾画、分级提示、保存草稿、提交
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { SliceViewer, type SliceViewerHandle, type Tool } from "../components/SliceViewer";
import LegacyVolumeViewer from "../components/LegacyVolumeViewer";
import { StaticSlice } from "../components/StaticSlice";
import { ErrorBox, HINT_ZH, Loading, ModeTag, fmtTime, axisOf } from "../components/common";
import { api, type AttemptState, type ExerciseDetail, type HintResponse, type SlicePayload } from "../lib/api";
import { b64ToBytes, bytesToB64, countOnes } from "../lib/mask";
import { defaultWL, type WindowLevel } from "../lib/render";
import SlideCommit from "../components/SlideCommit";
import JellyRadio from "../components/JellyRadio";

type SaveState = "saved" | "dirty" | "saving" | "error";
const MAX_UNDO = 60;

export default function Workbench() {
  const { id } = useParams();
  const exId = Number(id);
  const nav = useNavigate();
  const [ex, setEx] = useState<ExerciseDetail | null>(null);
  const [attempt, setAttempt] = useState<AttemptState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [sliceIdx, setSliceIdx] = useState(0);
  const [image, setImage] = useState<SlicePayload | null>(null);
  const [wl, setWl] = useState<WindowLevel | null>(null);
  const [tool, setTool] = useState<Tool>("brush");
  const [brush, setBrush] = useState(2);
  const [showMask, setShowMask] = useState(true);
  const [ver, setVer] = useState(0);
  const [save, setSave] = useState<SaveState>("saved");
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [hint, setHint] = useState<HintResponse | null>(null);
  const [hintLevels, setHintLevels] = useState<number[]>([]);
  const [hintBusy, setHintBusy] = useState(false);
  const [showRefContour, setShowRefContour] = useState(true);
  const [confirm, setConfirm] = useState<number[] | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const viewer = useRef<SliceViewerHandle>(null);

  // 每张切片独立的掩膜与撤销/重做栈（键 = 切片索引），避免切换切片时错用掩膜
  const masks = useRef(new Map<number, Uint8Array>());
  const history = useRef(new Map<number, { undo: Uint8Array[]; redo: Uint8Array[] }>());
  const dirty = useRef(new Set<number>());
  const strokeSnapshot = useRef<Uint8Array | null>(null);
  const imageCache = useRef(new Map<number, SlicePayload>());

  const isTarget = !!ex && ex.target_slices.includes(sliceIdx);

  // ---------------------------------------------------------------- 加载题目与作答
  const loadAttempt = useCallback(async (fresh: boolean, propagateError = false) => {
    setError(null);
    try {
      const detail = await api.get<ExerciseDetail>(`/api/exercises/${exId}`);
      const att = await api.post<AttemptState>(`/api/exercises/${exId}/attempts`, { new: fresh });
      masks.current = new Map();
      history.current = new Map();
      dirty.current = new Set();
      let restored = 0;
      for (const m of att.masks) {
        if (m.height !== detail.height || m.width !== detail.width || !detail.target_slices.includes(m.slice_index)) continue;
        masks.current.set(m.slice_index, b64ToBytes(m.mask));
        restored++;
      }
      for (const t of detail.target_slices) {
        if (!masks.current.has(t)) masks.current.set(t, new Uint8Array(detail.height * detail.width));
      }
      setEx(detail);
      setAttempt(att);
      setHintLevels(att.hints.map((h) => h.level));
      setHint(null);
      setSliceIdx(detail.target_slices[0]);
      setSave("saved");
      setSavedAt(att.masks.length ? att.updated_at : null);
      setNotice(restored ? `已恢复第 ${att.attempt_no} 次作答的草稿（${restored} 张切片，保存于 ${fmtTime(att.updated_at)}）` : null);
      setVer((v) => v + 1);
    } catch (e) {
      setError((e as Error).message);
      if (propagateError) throw e;
    }
  }, [exId]);

  useEffect(() => { imageCache.current = new Map(); setWl(null); setImage(null); loadAttempt(false); }, [loadAttempt]);

  // 切片影像
  useEffect(() => {
    if (!ex) return;
    let alive = true;
    const cached = imageCache.current.get(sliceIdx);
    if (cached) { setImage(cached); return; }
    api.get<SlicePayload>(`/api/exercises/${ex.id}/slices/${sliceIdx}`).then((s) => {
      if (!alive) return;
      imageCache.current.set(sliceIdx, s);
      setImage(s);
      setWl((w) => w ?? defaultWL(s));
    }).catch((e) => alive && setError(e.message));
    return () => { alive = false; };
  }, [ex, sliceIdx]);

  // ---------------------------------------------------------------- 保存
  const buildMasks = useCallback((indices: number[]) => indices.map((si) => ({
    slice_index: si, height: ex!.height, width: ex!.width, mask: bytesToB64(masks.current.get(si)!),
  })), [ex]);

  const saveDraft = useCallback(async (propagateError = false) => {
    if (!ex || !attempt || attempt.status !== "in_progress" || dirty.current.size === 0) return false;
    const indices = [...dirty.current];
    dirty.current.clear();
    setSave("saving");
    try {
      const r = await api.put<{ saved_at: string }>(`/api/attempts/${attempt.id}/draft`, {
        label_version_id: attempt.answer_label_version_id, masks: buildMasks(indices),
      });
      setSavedAt(r.saved_at);
      setSave(dirty.current.size ? "dirty" : "saved");
    } catch (e) {
      indices.forEach((i) => dirty.current.add(i));
      setSave("error");
      setNotice(`草稿保存失败：${(e as Error).message}`);
      if (propagateError) throw e;
    }
  }, [ex, attempt, buildMasks]);

  // 自动保存（停止操作 1.5 秒后）
  useEffect(() => {
    if (save !== "dirty") return;
    const t = setTimeout(saveDraft, 1500);
    return () => clearTimeout(t);
  }, [save, ver, saveDraft]);

  // 离开页面前提醒未保存
  useEffect(() => {
    const h = (e: BeforeUnloadEvent) => { if (dirty.current.size) { e.preventDefault(); } };
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, []);

  const markDirty = (si: number) => {
    dirty.current.add(si);
    setSave("dirty");
    setVer((v) => v + 1);
  };

  // ---------------------------------------------------------------- 编辑操作
  const hist = (si: number) => {
    let h = history.current.get(si);
    if (!h) { h = { undo: [], redo: [] }; history.current.set(si, h); }
    return h;
  };
  const curMask = isTarget ? masks.current.get(sliceIdx) ?? null : null;

  const onStrokeStart = () => { if (curMask) strokeSnapshot.current = curMask.slice(); };
  const onStrokeEnd = (changed: boolean) => {
    if (changed && strokeSnapshot.current) {
      const h = hist(sliceIdx);
      h.undo.push(strokeSnapshot.current);
      if (h.undo.length > MAX_UNDO) h.undo.shift();
      h.redo = [];
      markDirty(sliceIdx);
    }
    strokeSnapshot.current = null;
  };
  const onStrokeCancel = () => {
    if (curMask && strokeSnapshot.current) curMask.set(strokeSnapshot.current);
    strokeSnapshot.current = null;
    setVer((v) => v + 1);
  };
  const undo = () => {
    const h = hist(sliceIdx);
    const prev = h.undo.pop();
    if (!prev || !curMask) return;
    h.redo.push(curMask.slice());
    curMask.set(prev);
    markDirty(sliceIdx);
  };
  const redo = () => {
    const h = hist(sliceIdx);
    const next = h.redo.pop();
    if (!next || !curMask) return;
    h.undo.push(curMask.slice());
    curMask.set(next);
    markDirty(sliceIdx);
  };
  // 键盘快捷键
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.defaultPrevented || (e.target as HTMLElement)?.closest('[role="slider"]')) return;
      if ((e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); }
      else if (e.key === "b") setTool("brush");
      else if (e.key === "e") setTool("eraser");
      else if (e.key === "h") setTool("pan");
      else if (e.key === "ArrowUp" || e.key === "PageUp") goSlice(sliceIdx - 1);
      else if (e.key === "ArrowDown" || e.key === "PageDown") goSlice(sliceIdx + 1);
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  });

  const navigationDisabled = actionBusy || submitting || confirm !== null || save === "saving";
  const goSlice = (i: number) => {
    if (!ex || navigationDisabled || strokeSnapshot.current) return;
    const n = Math.max(0, Math.min(ex.n_slices - 1, i));
    if (n !== sliceIdx) setSliceIdx(n);
  };

  // ---------------------------------------------------------------- 提示
  const requestHint = async (level: 1 | 2 | 3) => {
    if (!attempt) return;
    setHintBusy(true);
    try {
      const r = await api.post<HintResponse>(`/api/attempts/${attempt.id}/hints`, { level, slice_index: level === 3 ? null : sliceIdx });
      setHintLevels(r.hints.map((h) => h.level));
      setHint((prev) => (level === 3 ? { ...(prev ?? r), teaching_note: r.teaching_note, hints: r.hints } : { ...r, teaching_note: prev?.teaching_note }));
    } catch (e) {
      setNotice((e as Error).message);
    } finally {
      setHintBusy(false);
    }
  };
  const maxHint = Math.max(0, ...hintLevels);
  const runAction = async (action: () => Promise<unknown>) => {
    setActionBusy(true);
    try { return await action(); }
    finally { setActionBusy(false); }
  };

  // ---------------------------------------------------------------- 提交
  const emptyTargets = () => ex!.target_slices.filter((t) => countOnes(masks.current.get(t)!) === 0);
  const trySubmit = () => {
    const empty = emptyTargets();
    setConfirm(empty);
  };
  const doSubmit = async () => {
    if (!ex || !attempt) return;
    setSubmitting(true);
    try {
      await api.post(`/api/attempts/${attempt.id}/submit`, {
        label_version_id: attempt.answer_label_version_id, masks: buildMasks(ex.target_slices),
      });
      dirty.current.clear();
      nav(`/result/${attempt.id}`);
    } catch (e) {
      setConfirm(null);
      setNotice(`提交失败：${(e as Error).message}`);
    } finally {
      setSubmitting(false);
    }
  };

  const refOverlays = useMemo(() => hint?.references ?? [], [hint]);

  if (error) return <div className="page"><ErrorBox error={error} onRetry={() => loadAttempt(false)} /></div>;
  if (!ex || !attempt || !wl) return <div className="page"><Loading text="正在载入真实 MRI 切片…" /></div>;

  if (attempt.status === "submitted") {
    return <div className="page"><p>该作答已提交。</p><Link className="btn" to={`/result/${attempt.id}`}>查看结果</Link></div>;
  }

  const drawnCount = ex.target_slices.filter((t) => countOnes(masks.current.get(t)!) > 0).length;
  const ax = axisOf(ex.plane);

  return (
    <div className="page workbench" data-testid="workbench">
      <div className="wb-head">
        <div>
          <div className="crumbs"><Link to="/bank">题库</Link><span>/</span>训练工作台</div>
          <h1>{ex.title} <ModeTag mode={ex.mode} /></h1>
          <p className="task-line"><strong>任务：</strong>勾画<strong>{ex.target_name}</strong>（{ex.target_description}）· 切面：<strong>{ex.plane_zh}</strong> · 第 {attempt.attempt_no} 次作答</p>
        </div>
        <div className="wb-status" aria-live="polite">
          {save === "saved" && <span className="save-ok">✓ {savedAt ? `草稿已保存 ${fmtTime(savedAt)}` : "尚无修改"}</span>}
          {save === "dirty" && <span className="save-dirty">● 未保存的修改</span>}
          {save === "saving" && <span className="save-dirty">保存中…</span>}
          {save === "error" && <span className="save-err">保存失败</span>}
        </div>
      </div>
      {notice && <div className="notice" role="status">{notice}<button className="link-btn" onClick={() => setNotice(null)}>关闭</button></div>}

      <div className="wb-grid">
        <section className="wb-main">
          <div className="current-badge">当前练习 · {ex.case_id} · {ex.plane_zh} 第 {sliceIdx + 1}/{ex.n_slices} 张（{ax} = {sliceIdx}）{isTarget ? " · ★ 目标切片" : " · 仅供观察"}</div>
          <LegacyVolumeViewer endpoint={`/api/exercises/${ex.id}/frames`} plane={ex.plane} index={sliceIdx}
            onSliceChange={goSlice} navigationDisabled={navigationDisabled} practiceMasks={showMask?masks.current:undefined} revision={ver}>
          <SliceViewer
            ref={viewer}
            image={image && image.slice_index === sliceIdx ? image : null}
            wl={wl}
            mask={curMask}
            maskVersion={ver}
            showMask={showMask}
            editable={isTarget}
            tool={tool}
            brushSize={brush}
            pixelAspect={image ? image.spacing_mm[0]/image.spacing_mm[1] : 1}
            orientation={ex.orientation}
            onStrokeStart={onStrokeStart}
            onStrokeEnd={onStrokeEnd}
            onStrokeCancel={onStrokeCancel}
            onBlockedDraw={() => setNotice("当前切片不是目标切片，仅供观察。请切换到带 ★ 的目标切片勾画。")}
            className="wb-viewer"
          />
          </LegacyVolumeViewer>
          <div className="slice-nav">
            <button className="btn btn-icon" onClick={() => goSlice(sliceIdx - 1)} aria-label="上一张切片" disabled={navigationDisabled || sliceIdx === 0}>‹</button>
            <input type="range" min={0} max={ex.n_slices - 1} value={sliceIdx} disabled={navigationDisabled} onChange={(e) => goSlice(Number(e.target.value))} aria-label="切片位置" />
            <button className="btn btn-icon" onClick={() => goSlice(sliceIdx + 1)} aria-label="下一张切片" disabled={navigationDisabled || sliceIdx === ex.n_slices - 1}>›</button>
          </div>
          <div className="target-chips">
            {ex.target_slices.map((t) => {
              const n = countOnes(masks.current.get(t)!);
              return (
                <button key={t} className={`chip ${t === sliceIdx ? "chip-active" : ""}`} disabled={navigationDisabled} onClick={() => goSlice(t)} data-testid={`target-${t}`}>
                  ★ {ax}={t} {n > 0 ? <span className="chip-done">已画 {n}px</span> : <span className="chip-todo">未画</span>}
                </button>
              );
            })}
          </div>
        </section>

        <aside className="wb-side">
          <div className="panel wb-tools">
            <h3>工具</h3>
            <JellyRadio
              className="wb-tool-picker"
              ariaLabel="绘制工具"
              items={[
                { value: "brush", label: "画笔" },
                { value: "eraser", label: "橡皮擦" },
                { value: "pan", label: "平移" },
              ]}
              value={tool}
              onChange={(value) => setTool(value as Tool)}
              chipColor="#eee6dc" activeColor="#80634e"
              textColor="#726354" activeTextColor="#fffaf4"
              size="lg" gap={6} radius={18} swell={0.12} barge={3}
              shrink={0.03} jelly={1} bounce={0.25} stagger={22}
            />
            <div className="tool-row wb-view-actions">
              <button className="btn" onClick={() => viewer.current?.zoomBy(1.25)} aria-label="放大">放大</button>
              <button className="btn" onClick={() => viewer.current?.zoomBy(0.8)} aria-label="缩小">缩小</button>
              <button className="btn" onClick={() => viewer.current?.fit()}>适应窗口</button>
              <button className="btn" onClick={() => image && setWl(defaultWL(image))}>恢复默认</button>
            </div>
            <div className="wb-tool-adjustments">
              <label className="field">笔刷直径：{brush} 像素（{(brush * ex.spacing_mm[1]).toFixed(1)} mm）
                <input type="range" min={1} max={8} value={brush} onChange={(e) => setBrush(Number(e.target.value))} />
              </label>
              <label className="field">窗位（亮度）：{wl.level.toFixed(0)}
                <input type="range" min={image?.vmin ?? 0} max={image?.vmax ?? 1000} step={1} value={wl.level} onChange={(e) => setWl({ ...wl, level: Number(e.target.value) })} />
              </label>
              <label className="field">窗宽（对比度）：{wl.window.toFixed(0)}
                <input type="range" min={1} max={Math.max(2, (image?.vmax ?? 1000) - (image?.vmin ?? 0))} step={1} value={wl.window} onChange={(e) => setWl({ ...wl, window: Number(e.target.value) })} />
              </label>
            </div>
            <label className="check"><input type="checkbox" checked={showMask} onChange={(e) => setShowMask(e.target.checked)} /> 显示我的轮廓</label>
          </div>

          <div className="panel">
            <h3>作答操作</h3>
            <p className="wb-singleline">已勾画 {drawnCount}/{ex.target_slices.length} 张目标切片。{maxHint > 0 ? `本次已使用${HINT_ZH[maxHint]}（将记录为辅助作答）。` : "未使用提示（自主作答）。"}</p>
            <div className="wb-commit-actions">
              <SlideCommit
                label="保存草稿" doneLabel="草稿已保存" errorLabel="保存失败，请重试"
                onConfirm={() => runAction(() => saveDraft(true))}
                disabled={actionBusy || submitting || confirm !== null || (save !== "dirty" && save !== "error")}
                width="100%" height={56} className="wb-commit"
                trackColor="#eee7dd" handleColor="#a88d70" successColor="#56785d" dangerColor="#b4483c"
              />
              <SlideCommit
                label="提交答案" doneLabel="请确认提交" errorLabel="暂时无法提交"
                onConfirm={trySubmit}
                disabled={actionBusy || submitting || confirm !== null || save === "saving"}
                width="100%" height={56} className="wb-commit"
                trackColor="#e5d4c3" handleColor="#89634e" successColor="#89634e" dangerColor="#b4483c"
              />
              <SlideCommit
                label="重新开始" doneLabel="已重新开始" errorLabel="重新开始失败"
                onConfirm={() => {
                  if (!window.confirm("将放弃当前草稿并开始新的作答，确定吗？")) return false;
                  return runAction(() => loadAttempt(true, true));
                }}
                disabled={actionBusy || submitting || confirm !== null || save === "saving"}
                width="100%" height={56} className="wb-commit"
                trackColor="#f1e3dd" handleColor="#ad735a" successColor="#56785d" dangerColor="#b4483c"
              />
            </div>
          </div>

          {ex.hints_allowed ? (
            <div className="panel panel-ref">
              <h3>分级提示 · 参考病例</h3>
              <p className="muted">提示按顺序解锁，使用记录会保存在学习记录中，用于区分自主作答和辅助作答。</p>
              <div className="tool-row">
                <button className="btn" disabled={hintBusy} onClick={() => requestHint(1)} data-testid="hint-1">提示一：相似切片{hint?.query_slice_index !== undefined && hint.query_slice_index !== sliceIdx ? "（当前切片）" : ""}</button>
                <button className="btn" disabled={hintBusy || !hintLevels.includes(1)} onClick={() => requestHint(2)} data-testid="hint-2">提示二：参考轮廓</button>
                <button className="btn" disabled={hintBusy || !hintLevels.includes(2)} onClick={() => requestHint(3)} data-testid="hint-3">提示三：观察要点</button>
              </div>
              {hint?.references && (
                <div className="ref-block" data-testid="ref-panel">
                  <div className="ref-warning">以下为<strong>学习参考库中的其他病例</strong>，不是当前题目的答案；不同病例的形态存在差异。</div>
                  <p className="muted small">检索对象：当前练习 {ax}={hint.query_slice_index}。{hint.method?.description} {hint.method?.excluded}</p>
                  {hint.level >= 2 && <label className="check"><input type="checkbox" checked={showRefContour} onChange={(e) => setShowRefContour(e.target.checked)} /> 显示参考轮廓（前部 橙 / 后部 蓝）</label>}
                  <div className="ref-grid">
                    {refOverlays.map((r) => (
                      <div key={`${r.case_id}-${r.slice_index}`} className="ref-card">
                        {r.image && (
                          <StaticSlice
                            image={r.image}
                            orientation={r.image.orientation}
                            layers={r.labels && showRefContour ? [{ labels: b64ToBytes(r.labels), contours: [{ value: 1, color: "#ff9800" }, { value: 2, color: "#29b6f6" }] }] : []}
                          />
                        )}
                        <div className="ref-meta">
                          <Link to={`/reference/${encodeURIComponent(r.case_id)}?slice=${r.slice_index}`}>打开三视图</Link>
                          <span>#{r.rank} 参考 {r.case_id} · {ax}={r.slice_index}</span>
                          <span title={hint.method?.score_note}>余弦相似度 {r.cosine.toFixed(3)}</span>
                          <div className="simbar" aria-hidden><div style={{ width: `${Math.max(0, (r.relative_to_top1 ?? 0)) * 100}%` }} /></div>
                        </div>
                      </div>
                    ))}
                  </div>
                  <p className="muted small">{hint.method?.score_note}</p>
                </div>
              )}
              {hint?.teaching_note && <div className="teaching-note" data-testid="teaching-note">{hint.teaching_note}</div>}
            </div>
          ) : (
            <div className="panel"><h3>测验模式</h3><p className="muted wb-singleline">测验不提供提示与参考病例；提交前不会显示任何标准答案。</p></div>
          )}
          <div className="panel"><h3>题目说明</h3><p className="pre">{ex.instructions}</p></div>
        </aside>
      </div>

      {confirm && (
        <div className="modal-bg" role="dialog" aria-modal="true" aria-label="确认提交">
          <div className="modal">
            <h3>确认提交？</h3>
            {confirm.length > 0
              ? <p className="warn-text">以下目标切片尚未勾画：{confirm.map((c) => `${ax}=${c}`).join("、")}，这些切片将按 0 分计算。</p>
              : <p>全部 {ex.target_slices.length} 张目标切片均已勾画。</p>}
            <p className="muted">提交后将显示数据集标准标注与评分，本次作答不能再修改。</p>
            <div className="tool-row">
              <button className="btn" onClick={() => setConfirm(null)} disabled={submitting}>返回修改</button>
              <button className="btn btn-primary" onClick={doSubmit} disabled={submitting} data-testid="confirm-submit">{submitting ? "评分中…" : "确认提交"}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

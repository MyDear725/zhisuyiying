"""离线数据流水线：获取 -> 安全解压 -> 配对与校验 -> 规范化 -> 切片索引 -> 分组 -> 检索索引 -> 入库。

被 scripts/init_data.py 与 scripts/build_index.py 调用。在线服务不会执行这里的任何步骤。
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import shutil
import tarfile
import time
import urllib.request
from pathlib import Path, PurePosixPath

import nibabel as nib
import numpy as np
from skimage.transform import resize

from . import db as dbm
from .config import Settings
from .imaging import extract_slice, n_slices, slice_shape
from .retrieval import compute_feature, load_index, save_index

log = logging.getLogger("zsyy.pipeline")

MAX_MEMBER_BYTES = 200 * 1024 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024

# 题目说明与教学说明的通用模板；数据集 spec 的 "text" 字段可覆盖（见 config/dataset_config.json）
GENERIC_TEXT = {
    "practice": "在标有 ★ 的{plane_zh}目标切片上勾画{target}。可滚动查看相邻切片辅助判断；"
                "需要时可使用分级提示，提示使用情况会被记录。",
    "exam": "测验模式：在标有 ★ 的{plane_zh}目标切片上勾画{target}。测验不提供提示与参考病例，提交前不显示任何标准答案。",
    "teaching_note": "观察要点（默认教学说明，教师可在管理页修改）：\n1. 方位以图像四周的方向标记为准。\n"
                     "2. 边界不清时，可前后滚动相邻切片，观察结构的连续性后再勾画。",
}


def exercise_text(cfg: dict, key: str, plane: str) -> str:
    tpl = cfg.get("text", {}).get(key) or GENERIC_TEXT[key]
    return tpl.replace("{plane_zh}", PLANE_ZH[plane]).replace("{target}", cfg["training_target"]["name"])


PLANE_ZH = {"sagittal": "矢状面", "coronal": "冠状面", "axial": "轴状面"}


# ------------------------------------------------------------------ 获取与解压

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def acquire_archive(settings: Settings, cfg: dict, archive: Path | None, report: dict) -> Path:
    url = cfg["dataset"].get("url") or ""
    name = cfg["dataset"].get("archive_name") or (url.rstrip("/").rsplit("/", 1)[-1] if url else "") or "dataset.tar"
    if "/" in name or "\\" in name or name.startswith("."):
        raise ValueError(f"非法的数据包文件名：{name!r}")
    dest = settings.raw_dir / name
    if archive is not None:
        archive = archive.resolve()
        if not archive.is_file():
            raise FileNotFoundError(f"指定的数据包不存在：{archive}")
        report["archive_source"] = f"local:{archive}"
        src = archive
    elif dest.is_file():
        report["archive_source"] = f"cached:{dest}"
        src = dest
    else:
        settings.raw_dir.mkdir(parents=True, exist_ok=True)
        if not url:
            raise FileNotFoundError("未配置下载地址，请用 --archive 指定本地数据包")
        log.info("下载数据包 %s", url)
        tmp = dest.with_suffix(".part")
        req = urllib.request.Request(url, headers={"User-Agent": "zhisuyiying-init/0.1"})
        with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f)
        tmp.replace(dest)
        report["archive_source"] = f"downloaded:{url}"
        src = dest
    digest = sha256_file(src)
    report["archive_sha256"] = digest
    report["archive_bytes"] = src.stat().st_size
    expected = cfg["dataset"].get("expected_sha256")
    report["archive_sha256_matches_expected"] = (digest == expected) if expected else None
    if expected and digest != expected:
        log.warning("数据包 SHA-256 与配置记录不一致：%s（期望 %s）", digest, expected)
    return src


def _is_hidden_junk(parts: tuple[str, ...]) -> str | None:
    name = parts[-1]
    if name.startswith("._"):
        return "macOS AppleDouble 元数据文件（._*）"
    if name == ".DS_Store":
        return "macOS .DS_Store 系统文件"
    if any(p.startswith(".") for p in parts):
        return "隐藏文件或位于隐藏目录"
    return None


def safe_extract(archive: Path, dest: Path, report: dict) -> Path:
    """逐成员安全解压：拒绝绝对路径、'..'、链接与设备文件；跳过系统隐藏文件。"""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    dest_resolved = dest.resolve()
    skipped, extracted, total = [], 0, 0
    with tarfile.open(archive, "r:*") as tf:
        for m in tf:
            name = m.name
            pp = PurePosixPath(name)
            parts = tuple(p for p in pp.parts if p not in ("", "."))
            if pp.is_absolute() or ".." in parts or not parts:
                skipped.append({"member": name, "reason": "路径越界（绝对路径或包含 ..），已拒绝"})
                continue
            if not (m.isfile() or m.isdir()):
                skipped.append({"member": name, "reason": "非普通文件（链接/设备等），已拒绝"})
                continue
            junk = _is_hidden_junk(parts)
            if junk:
                skipped.append({"member": name, "reason": junk})
                continue
            target = dest.joinpath(*parts)
            if not str(target.resolve()).startswith(str(dest_resolved)):
                skipped.append({"member": name, "reason": "解析后路径越界，已拒绝"})
                continue
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if m.size > MAX_MEMBER_BYTES:
                skipped.append({"member": name, "reason": f"单文件过大（{m.size} 字节），已拒绝"})
                continue
            total += m.size
            if total > MAX_TOTAL_BYTES:
                raise RuntimeError("解压总量超过上限，疑似异常数据包")
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            assert src is not None
            with target.open("wb") as f:
                shutil.copyfileobj(src, f)
            extracted += 1
    report["extraction"] = {"extracted_files": extracted, "skipped": skipped, "skipped_count": len(skipped)}
    return dest


# ------------------------------------------------------------------ 配对与校验

def _rel(p: str) -> str:
    return p[2:] if p.startswith("./") else p


def validate_pair(root: Path, entry: dict, allowed: set[int], cfg: dict | None = None) -> tuple[dict | None, str | None]:
    cfg = cfg or {}
    img_rel, lab_rel = _rel(entry["image"]), _rel(entry["label"])
    case_id = Path(img_rel).name.replace(".nii.gz", "")
    if Path(lab_rel).name != Path(img_rel).name:
        return None, f"{case_id}: 影像与标签文件名不一致（{img_rel} / {lab_rel}）"
    ip, lp = root / img_rel, root / lab_rel
    if not ip.is_file():
        return None, f"{case_id}: 缺少影像文件 {img_rel}"
    if not lp.is_file():
        return None, f"{case_id}: 缺少标签文件 {lab_rel}"
    try:
        img = nib.load(str(ip))
        lab = nib.load(str(lp))
        img_data = np.asarray(img.dataobj)
        lab_data = np.asarray(lab.dataobj)
    except Exception as exc:
        return None, f"{case_id}: 文件无法读取（可能已损坏）：{exc}"
    if img_data.ndim != 3 or lab_data.ndim != 3:
        return None, f"{case_id}: 不是三维影像（影像 {img_data.shape}，标签 {lab_data.shape}）"
    if img_data.shape != lab_data.shape:
        return None, f"{case_id}: 影像与标签尺寸不一致 {img_data.shape} vs {lab_data.shape}"
    if not np.allclose(img.affine, lab.affine, atol=1e-4):
        return None, f"{case_id}: 影像与标签仿射矩阵不一致"
    if not np.all(np.isfinite(img_data)):
        return None, f"{case_id}: 影像包含 NaN/Inf"
    if not np.all(np.equal(np.mod(lab_data, 1), 0)):
        return None, f"{case_id}: 标签包含非整数取值"
    vals = set(np.unique(lab_data).astype(int).tolist())
    if not vals <= allowed:
        return None, f"{case_id}: 标签包含非法取值 {sorted(vals - allowed)}"
    if not (vals - {0}):
        return None, f"{case_id}: 标签无前景"
    zooms = tuple(float(z) for z in img.header.get_zooms()[:3])
    if min(zooms) <= 0:
        return None, f"{case_id}: 体素间距非法 {zooms}"

    orig_ax = nib.aff2axcodes(img.affine)
    img_c = nib.as_closest_canonical(img)
    lab_c = nib.as_closest_canonical(lab)
    image = np.asarray(img_c.dataobj).astype(np.float32)
    label = np.rint(np.asarray(lab_c.dataobj)).astype(np.uint8)
    if image.shape != label.shape or not np.allclose(img_c.affine, lab_c.affine, atol=1e-4):
        return None, f"{case_id}: 规范化方向后影像与标签不一致"
    canon_ax = nib.aff2axcodes(img_c.affine)
    if set(np.unique(label).tolist()) != vals:
        return None, f"{case_id}: 方向转换后标签取值发生变化"

    # 方向与标签一致性检查（可选，由 spec 的 orientation_check 定义；海马：标签 1 前部质心应在标签 2 的 A 方向）
    oc = cfg.get("orientation_check")
    ant_minus_post = None
    if oc:
        c1 = np.nonzero(label == oc["label_a"])[oc["axis"]]
        c2 = np.nonzero(label == oc["label_b"])[oc["axis"]]
        ant_minus_post = float(c1.mean() - c2.mean()) if c1.size and c2.size else None

    p_low, p_high = np.percentile(image, [0.5, 99.5]).astype(float).tolist()
    meta = {
        "case_id": case_id,
        "image_file": img_rel,
        "label_file": lab_rel,
        "orig_shape": list(img_data.shape),
        "shape": list(image.shape),
        "orig_dtype": str(img.get_data_dtype()),
        "spacing_mm": [float(z) for z in img_c.header.get_zooms()[:3]],
        "orig_axcodes": list(orig_ax),
        "canonical_axcodes": list(canon_ax),
        "orig_affine": np.round(img.affine, 6).tolist(),
        "canonical_affine": np.round(img_c.affine, 6).tolist(),
        "label_values": sorted(vals),
        "p_low": round(p_low, 4),
        "p_high": round(p_high, 4),
        "intensity_min": float(image.min()),
        "intensity_max": float(image.max()),
        "modality": cfg.get("dataset", {}).get("modality", "MRI"),
        "anterior_minus_posterior_centroid_y": ant_minus_post,
    }
    return {"meta": meta, "image": image, "label": label}, None


# ------------------------------------------------------------------ 切片与分组

def slice_table(label: np.ndarray, plane: str, fg_labels: list[int], rule: dict) -> list[dict]:
    rows = []
    for i in range(n_slices(label.shape, plane)):
        s = extract_slice(label, plane, i)
        rows.append({
            "slice_index": i,
            "fg_area_px": int(np.isin(s, fg_labels).sum()),
            "anterior_px": int((s == 1).sum()),
            "posterior_px": int((s == 2).sum()),
        })
    max_area = max(r["fg_area_px"] for r in rows)
    thr = max(rule["min_area_px"], rule["min_fraction_of_max"] * max_area)
    for r in rows:
        r["qualifies"] = bool(r["fg_area_px"] >= thr and r["fg_area_px"] > 0)
        r["is_target"] = False
    chosen: list[int] = []
    for r in sorted((r for r in rows if r["qualifies"]), key=lambda r: (-r["fg_area_px"], r["slice_index"])):
        if all(abs(r["slice_index"] - c) >= rule["min_target_spacing"] for c in chosen):
            chosen.append(r["slice_index"])
        if len(chosen) >= rule["targets_per_case"]:
            break
    for r in rows:
        r["is_target"] = r["slice_index"] in chosen
    return rows


def make_splits(case_ids: list[str], split_cfg: dict) -> dict[str, str]:
    ids = sorted(case_ids)
    rng = random.Random(split_cfg["seed"])
    rng.shuffle(ids)
    n = len(ids)
    n_eval = round(n * split_cfg["eval"])
    n_prac = round(n * split_cfg["practice"])
    out = {}
    for i, cid in enumerate(ids):
        out[cid] = "eval" if i < n_eval else ("practice" if i < n_eval + n_prac else "reference")
    return out


# ------------------------------------------------------------------ 检索索引

def _ds_id(settings: Settings, cfg: dict) -> str:
    return cfg.get("id") or settings.dataset_id or "msd_task04_hippocampus"


def build_retrieval_index(settings: Settings, cfg: dict, conn) -> dict:
    """为参考库中所有合格切片计算特征。只读取影像强度，不读取标签。"""
    from .store import load_case
    plane = cfg["plane"]
    rcfg = cfg["retrieval"]
    target = cfg["training_target"]["id"]
    rows = conn.execute(
        "SELECT s.case_id, s.slice_index FROM slices s JOIN cases c ON c.case_id = s.case_id "
        "WHERE c.split = 'reference' AND s.plane = ? AND s.qualifies = 1 AND c.dataset_id = ?"
        " ORDER BY s.case_id, s.slice_index", (plane, _ds_id(settings, cfg))).fetchall()
    feats, entries, tmasks = [], [], []
    fg = cfg["training_target"]["foreground_labels"]
    for r in rows:
        case = load_case(r["case_id"])
        img = case.image_slice(plane, r["slice_index"])
        feats.append(compute_feature(img, case.meta["p_low"], case.meta["p_high"], rcfg))
        # 参考库标准掩膜：只供"检索标签迁移"候选生成器使用，不参与特征与检索计算
        tmasks.append(case.target_slice(plane, r["slice_index"], fg))
        entries.append({"case_id": r["case_id"], "plane": plane, "slice_index": int(r["slice_index"]),
                        "modality": case.meta["modality"], "target": target})
    if not feats:
        raise RuntimeError("参考库为空，无法建立检索索引")
    F = np.stack(feats)
    built = dbm.now_iso()
    meta = {"method_id": rcfg["method_id"], "config": rcfg, "n_entries": len(entries),
            "feature_dim": int(F.shape[1]), "built_at": built,
            "source_split": "reference", "uses_labels": False,
            "transfer_masks_note": "transfer_masks.npz 保存参考库切片的标准掩膜，仅用于候选标签生成，检索特征不使用标签"}
    save_index(settings.retrieval_dir, F, entries, meta, tmasks)
    with dbm.transaction(conn):
        # 数据库中的索引登记表只作记录；row_id 在数据集内对应 features.npy 的行号
        conn.execute("DELETE FROM retrieval_index WHERE case_id IN (SELECT case_id FROM cases WHERE dataset_id=?)",
                     (_ds_id(settings, cfg),))
        conn.executemany(
            "INSERT INTO retrieval_index(case_id, plane, slice_index, method_id, built_at, dataset_row) VALUES (?,?,?,?,?,?)",
            [(e["case_id"], e["plane"], e["slice_index"], rcfg["method_id"], built, i) for i, e in enumerate(entries)])
    return meta


def retrieval_sanity_check(settings: Settings, cfg: dict, conn, n_random: int = 10) -> dict:
    """功能性自检（非科研结论）：评估集目标切片的 Top-1 检索结果的标准掩膜，
    按最近邻缩放后与查询 GT 的 Dice，对比随机参考切片。查询特征不使用 GT；
    GT 只在离线评估阶段用于计算这一指标。"""
    from .scoring import counts, overlap_metrics
    from .store import load_case
    plane = cfg["plane"]
    fg = cfg["training_target"]["foreground_labels"]
    idx = load_index(settings.retrieval_dir)
    rows = conn.execute(
        "SELECT s.case_id, s.slice_index FROM slices s JOIN cases c ON c.case_id = s.case_id "
        "WHERE c.split = 'eval' AND s.plane = ? AND s.is_target = 1 AND c.dataset_id = ?",
        (plane, _ds_id(settings, cfg))).fetchall()
    rng = random.Random(0)
    top1, rand = [], []

    def transfer_dice(ref_case: str, ref_idx: int, gt: np.ndarray) -> float:
        m = load_case(ref_case).target_slice(plane, ref_idx, fg)
        m = resize(m.astype(np.float32), gt.shape, order=0, anti_aliasing=False, preserve_range=True) > 0.5
        return overlap_metrics(counts(m, gt))[0]

    for r in rows:
        case = load_case(r["case_id"])
        img = case.image_slice(plane, r["slice_index"])
        gt = case.target_slice(plane, r["slice_index"], fg)
        q = compute_feature(img, case.meta["p_low"], case.meta["p_high"], cfg["retrieval"])
        hits = idx.search(q, plane=plane, modality=cfg["dataset"].get("modality", "MRI"), target=cfg["training_target"]["id"],
                          exclude_case_ids={case.case_id}, k=1)
        top1.append(transfer_dice(hits[0]["case_id"], hits[0]["slice_index"], gt))
        for _ in range(n_random):
            e = idx.entries[rng.randrange(len(idx.entries))]
            rand.append(transfer_dice(e["case_id"], e["slice_index"], gt))
    return {
        "description": "评估集目标切片：Top-1 检索参考切片的标准掩膜迁移 Dice vs 随机参考切片（功能性自检，非科研结论，分组不保证受试者独立）",
        "n_queries": len(rows),
        "top1_transfer_dice_mean": round(float(np.mean(top1)), 4) if top1 else None,
        "random_transfer_dice_mean": round(float(np.mean(rand)), 4) if rand else None,
    }


# ------------------------------------------------------------------ 主流程

def run_init(settings: Settings, cfg: dict, archive: Path | None = None, reset_db: bool = False,
             skip_extract: bool = False) -> dict:
    t0 = time.time()
    started = dbm.now_iso()
    report: dict = {"started_at": started, "dataset": cfg["dataset"]["name"], "plane": cfg["plane"],
                    "training_target": cfg["training_target"]}
    from .adapters import ADAPTERS
    ds_id = cfg.get("id") or settings.dataset_id or "msd_task04_hippocampus"
    report["dataset_id"] = ds_id
    fmt = cfg.get("format", "msd")
    if fmt not in ADAPTERS:
        raise ValueError(f"未注册的数据集格式：{fmt}")
    adapter = ADAPTERS[fmt]
    report["format"] = fmt
    root = adapter.prepare(settings, cfg, archive, skip_extract, report)
    entries = adapter.pairs(root, cfg, report)

    allowed = set(cfg["dataset"]["allowed_label_values"])
    fg = cfg["training_target"]["foreground_labels"]
    plane = cfg["plane"]
    rule = cfg["slice_selection"]
    settings.cases_dir.mkdir(parents=True, exist_ok=True)

    valid: dict[str, dict] = {}
    excluded: list[str] = []
    orient_ok = orient_bad = 0
    conn0 = dbm.connect(settings.db_path)
    dbm.init_schema(conn0)
    owned = {r["case_id"]: r["dataset_id"] for r in conn0.execute("SELECT case_id, dataset_id FROM cases")}
    conn0.close()
    for entry in sorted(entries, key=lambda e: e["image"]):
        cid_guess = Path(_rel(entry["image"])).name.replace(".nii.gz", "")
        if owned.get(cid_guess, ds_id) != ds_id:
            excluded.append(f"{cid_guess}: 病例编号已被数据集 {owned[cid_guess]} 使用（病例编号须全局唯一）")
            continue
        res, err = validate_pair(root, entry, allowed, cfg)
        if err:
            excluded.append(err)
            log.warning(err)
            continue
        assert res is not None
        meta = res["meta"]
        rows = slice_table(res["label"], plane, fg, rule)
        if not any(r["is_target"] for r in rows):
            excluded.append(f"{meta['case_id']}: 主切面上没有满足筛选规则的切片")
            continue
        d = meta["anterior_minus_posterior_centroid_y"]
        if d is not None:
            if d > 0:
                orient_ok += 1
            else:
                orient_bad += 1
        meta["plane"] = plane
        meta["dataset_id"] = ds_id
        meta["slice_hw"] = list(slice_shape(res["image"].shape, plane))
        np.savez_compressed(settings.cases_dir / f"{meta['case_id']}.npz", image=res["image"],
                            label=res["label"], meta=np.array(json.dumps(meta)))
        valid[meta["case_id"]] = {"meta": meta, "rows": rows}

    if not valid:
        raise ValueError("没有通过校验的数据对：" + str(excluded[:3]))
    report["validation"] = {
        "valid_pairs": len(valid), "excluded": excluded, "excluded_count": len(excluded),
        "orig_axcodes": _counter(tuple(v["meta"]["orig_axcodes"]) for v in valid.values()),
        "canonical_axcodes": _counter(tuple(v["meta"]["canonical_axcodes"]) for v in valid.values()),
        "spacing_mm": _counter(tuple(v["meta"]["spacing_mm"]) for v in valid.values()),
        "shape_range": {
            "min": np.min([v["meta"]["shape"] for v in valid.values()], axis=0).tolist(),
            "max": np.max([v["meta"]["shape"] for v in valid.values()], axis=0).tolist(),
        },
        "orientation_label_check": ({
            "rule": cfg["orientation_check"].get("rule", ""),
            "consistent": orient_ok, "inconsistent": orient_bad,
        } if cfg.get("orientation_check") else {"rule": "该数据集未配置标签方位一致性检查", "consistent": None,
                                                 "inconsistent": None}),
        "affine_note": cfg.get("affine_note", "界面只显示由轴编码推导的方位字母，不推断左/右侧。"),
    }

    fixed = cfg.get("fixed_splits")
    if fixed is not None:
        if set(fixed) != set(valid) or any(v not in ("reference", "practice", "eval") for v in fixed.values()):
            raise ValueError("fixed_splits必须与通过校验的病例一一对应，且取值合法")
        splits = dict(fixed)
    else:
        splits = make_splits(list(valid), cfg["split"])
    report["split"] = {
        "counts": _counter(splits.values()),
        "unit": "影像文件（病例）",
        "subject_independent": False,
        "note": cfg["split"].get("note", "按影像文件随机分组，分组不保证受试者独立，分数仅为功能演示。"),
    }
    n_slices_total = sum(len(v["rows"]) for v in valid.values())
    n_qual = sum(sum(r["qualifies"] for r in v["rows"]) for v in valid.values())
    n_tgt = sum(sum(r["is_target"] for r in v["rows"]) for v in valid.values())
    report["slices"] = {"plane": plane, "total": n_slices_total, "qualifying": n_qual, "targets": n_tgt,
                        "rule": rule}

    # ---------- 入库
    if reset_db and settings.db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(settings.db_path) + suffix)
            if p.exists():
                p.unlink()
    conn = dbm.connect(settings.db_path)
    dbm.init_schema(conn)
    created = updated = kept = 0
    with dbm.transaction(conn):
        for cid, v in valid.items():
            m = v["meta"]
            conn.execute(
                "INSERT INTO cases(case_id, image_file, label_file, split, modality, shape_json, spacing_json,"
                " orig_axcodes, canon_axcodes, affine_json, p_low, p_high, subject_id, created_at, dataset_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?)"
                " ON CONFLICT(case_id) DO UPDATE SET split=excluded.split, shape_json=excluded.shape_json,"
                " spacing_json=excluded.spacing_json, orig_axcodes=excluded.orig_axcodes,"
                " canon_axcodes=excluded.canon_axcodes, affine_json=excluded.affine_json,"
                " p_low=excluded.p_low, p_high=excluded.p_high",
                (cid, m["image_file"], m["label_file"], splits[cid], m["modality"], json.dumps(m["shape"]),
                 json.dumps(m["spacing_mm"]), "".join(m["orig_axcodes"]), "".join(m["canonical_axcodes"]),
                 json.dumps(m["canonical_affine"]), m["p_low"], m["p_high"], started, ds_id))
            h, w = m["slice_hw"]
            for r in v["rows"]:
                conn.execute(
                    "INSERT INTO slices(case_id, plane, slice_index, height, width, fg_area_px, anterior_px,"
                    " posterior_px, qualifies, is_target) VALUES (?,?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT(case_id, plane, slice_index) DO UPDATE SET height=excluded.height,"
                    " width=excluded.width, fg_area_px=excluded.fg_area_px, anterior_px=excluded.anterior_px,"
                    " posterior_px=excluded.posterior_px, qualifies=excluded.qualifies, is_target=excluded.is_target",
                    (cid, plane, r["slice_index"], h, w, r["fg_area_px"], r["anterior_px"], r["posterior_px"],
                     int(r["qualifies"]), int(r["is_target"])))
            gt = conn.execute("SELECT id FROM label_versions WHERE case_id=? AND plane=? AND source='dataset_gt'"
                              " AND version=1", (cid, plane)).fetchone()
            if gt is None:
                cur = conn.execute(
                    "INSERT INTO label_versions(case_id, plane, source, version, review_status, method, storage,"
                    " notes, created_by, created_at) VALUES (?,?,'dataset_gt',1,'verified',?,'case_npz',?,?,?)",
                    (cid, plane, cfg["dataset"].get("gt_method", "manual_dataset"),
                     cfg["dataset"].get("gt_note", f"{cfg['dataset']['name']} 数据集原始标注"), "init_data", started))
                gt_id = cur.lastrowid
            else:
                gt_id = gt["id"]
            split = splits[cid]
            if split in ("practice", "eval"):
                mode = "practice" if split == "practice" else "exam"
                targets = [r["slice_index"] for r in v["rows"] if r["is_target"]]
                ex = conn.execute("SELECT id FROM exercises WHERE case_id=? AND plane=? AND target=? AND mode=?",
                                  (cid, plane, cfg["training_target"]["id"], mode)).fetchone()
                if ex is None:
                    title = f"{'练习' if mode == 'practice' else '测验'} · {cid} · {cfg['training_target']['name']}"
                    conn.execute(
                        "INSERT INTO exercises(case_id, plane, target, mode, target_slices_json,"
                        " answer_label_version_id, status, title, instructions, teaching_note, created_at, updated_at)"
                        " VALUES (?,?,?,?,?,?,'published',?,?,?,?,?)",
                        (cid, plane, cfg["training_target"]["id"], mode, json.dumps(sorted(targets)), gt_id, title,
                         exercise_text(cfg, mode, plane), exercise_text(cfg, "teaching_note", plane),
                         started, started))
                    created += 1
                else:
                    has_attempts = conn.execute("SELECT 1 FROM attempts WHERE exercise_id=? LIMIT 1",
                                                (ex["id"],)).fetchone()
                    if has_attempts:
                        kept += 1  # 已有作答的题目不改动目标切片，避免历史记录错配
                    else:
                        conn.execute("UPDATE exercises SET target_slices_json=?, updated_at=? WHERE id=?",
                                     (json.dumps(sorted(targets)), started, ex["id"]))
                        updated += 1
    report["exercises"] = {"created": created, "updated_targets": updated, "kept_with_attempts": kept,
                           "total": conn.execute("SELECT COUNT(*) FROM exercises e JOIN cases c ON c.case_id=e.case_id"
                                                 " WHERE c.dataset_id=?", (ds_id,)).fetchone()[0]}

    report["retrieval_index"] = build_retrieval_index(settings, cfg, conn)
    report["retrieval_sanity"] = retrieval_sanity_check(settings, cfg, conn)
    report["finished_at"] = dbm.now_iso()
    report["elapsed_s"] = round(time.time() - t0, 1)
    settings.derived_dir.mkdir(parents=True, exist_ok=True)
    settings.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (settings.derived_dir / "splits.json").write_text(json.dumps(
        {"note": report["split"]["note"], "splits": splits}, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_slice_index(settings, valid, splits)
    with dbm.transaction(conn):
        conn.execute("INSERT INTO import_runs(started_at, finished_at, report_json, dataset_id) VALUES (?,?,?,?)",
                     (started, report["finished_at"], json.dumps(report, ensure_ascii=False), ds_id))
    conn.close()
    return report


def _write_slice_index(settings: Settings, valid: dict, splits: dict) -> None:
    lines = ["case_id,split,plane,slice_index,height,width,fg_area_px,anterior_px,posterior_px,qualifies,is_target"]
    case_lines = ["case_id,split,image_file,label_file,shape,spacing_mm,orig_axcodes,n_targets"]
    for cid, v in sorted(valid.items()):
        m = v["meta"]
        h, w = m["slice_hw"]
        for r in v["rows"]:
            lines.append(f"{cid},{splits[cid]},{m['plane']},{r['slice_index']},{h},{w},{r['fg_area_px']},"
                         f"{r['anterior_px']},{r['posterior_px']},{int(r['qualifies'])},{int(r['is_target'])}")
        case_lines.append(f"{cid},{splits[cid]},{m['image_file']},{m['label_file']},"
                          f"{'x'.join(map(str, m['shape']))},{'x'.join(map(str, m['spacing_mm']))},"
                          f"{''.join(m['orig_axcodes'])},{sum(r['is_target'] for r in v['rows'])}")
    (settings.derived_dir / "slice_index.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (settings.derived_dir / "case_index.csv").write_text("\n".join(case_lines) + "\n", encoding="utf-8")


def _counter(it) -> dict:
    out: dict = {}
    for x in it:
        k = x if isinstance(x, str) else "×".join(map(str, x)) if isinstance(x, tuple) else str(x)
        out[k] = out.get(k, 0) + 1
    return out

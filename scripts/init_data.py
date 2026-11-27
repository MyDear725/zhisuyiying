"""数据初始化：下载/读取数据包 -> 安全解压 -> 配对校验 -> 方向规范化 -> 切片索引 -> 分组 -> 检索索引 -> 数据库。

用法：
  python scripts/init_data.py                      # 自动下载（已下载则复用 data/raw 中的缓存）
  python scripts/init_data.py --archive D:\\Task04_Hippocampus.tar   # 使用本地数据包
  python scripts/init_data.py --reset-db           # 清空数据库（会删除学习记录！）后重新导入
  python scripts/init_data.py --dataset msd_task02_heart [--archive 本地包]   # 导入其他已登记的数据集
  python scripts/init_data.py --list               # 列出数据集目录与导入状态

原始数据保存在 data/raw/，派生数据单独保存在 data/derived/，处理报告见 data/derived/init_report.json。
其他数据集分别保存在 data/raw/<数据集编号>/ 与 data/derived/<数据集编号>/。
"""
import argparse
import json
import logging
from pathlib import Path

import _bootstrap  # noqa: F401
from app import datasets as dsm
from app import db as dbm
from app.config import get_settings, load_dataset_config
from app.pipeline import run_init


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--archive", type=Path, help="本地数据包路径（如 Task04_Hippocampus.tar；不指定则下载）")
    ap.add_argument("--dataset", default=dsm.DEFAULT_DATASET_ID, help="数据集编号（见 --list），默认海马")
    ap.add_argument("--list", action="store_true", help="列出数据集目录与导入状态后退出")
    ap.add_argument("--reset-db", action="store_true", help="删除现有数据库后重建（会丢失学习记录）")
    ap.add_argument("--skip-extract", action="store_true", help="若已解压则跳过下载与解压")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    base = get_settings()
    conn = dbm.connect(base.db_path)
    dbm.init_schema(conn)
    if args.list:
        for d in dsm.list_datasets(conn, base)["datasets"]:
            print(f"{d['id']:<28} {d['organ']:<6} {d['status_zh']:<18} {d.get('install_command') or ''}")
        return
    if args.dataset == dsm.DEFAULT_DATASET_ID:
        settings = dsm.default_settings(base)
    else:
        try:
            settings = dsm.settings_for(base, args.dataset, conn)
        except KeyError as exc:
            raise SystemExit(f"{exc}。请先在 config/catalog.json 登记并提供导入配置，或通过教师接口注册。")
    conn.close()
    cfg = dsm.validate_spec(load_dataset_config(settings))
    if args.reset_db and args.dataset != dsm.DEFAULT_DATASET_ID:
        raise SystemExit("--reset-db 会删除整个数据库（包含所有数据集与学习记录），只允许在导入默认数据集时使用")
    report = run_init(settings, cfg, archive=args.archive, reset_db=args.reset_db, skip_extract=args.skip_extract)
    v = report["validation"]
    print(json.dumps({
        "archive_sha256_matches_expected": report.get("archive_sha256_matches_expected"),
        "file_counts": {k: report["file_counts"][k] for k in ("imagesTr", "labelsTr", "imagesTs")},
        "skipped_archive_members": report.get("extraction", {}).get("skipped_count"),
        "valid_pairs": v["valid_pairs"], "excluded": v["excluded_count"],
        "orientation_label_check": v["orientation_label_check"],
        "split": report["split"]["counts"], "slices": {k: report["slices"][k] for k in ("total", "qualifying", "targets")},
        "exercises": report["exercises"], "retrieval_entries": report["retrieval_index"]["n_entries"],
        "retrieval_sanity": report["retrieval_sanity"], "elapsed_s": report["elapsed_s"],
        "report": str(settings.report_path),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

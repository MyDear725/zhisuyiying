"""单独重建相似切片检索索引（修改 config/dataset_config.json 中 retrieval 参数后使用）。"""
import argparse
import json

import _bootstrap  # noqa: F401
from app import datasets as dsm
from app import db as dbm
from app.config import get_settings, load_dataset_config
from app.pipeline import build_retrieval_index, retrieval_sanity_check


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", default=dsm.DEFAULT_DATASET_ID)
    args = ap.parse_args()
    base = get_settings()
    conn = dbm.connect(base.db_path)
    dbm.init_schema(conn)
    settings = (dsm.default_settings(base) if args.dataset == dsm.DEFAULT_DATASET_ID
                else dsm.settings_for(base, args.dataset, conn))
    cfg = load_dataset_config(settings)
    meta = build_retrieval_index(settings, cfg, conn)
    sanity = retrieval_sanity_check(settings, cfg, conn)
    conn.close()
    print(json.dumps({"index": meta, "sanity": sanity}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

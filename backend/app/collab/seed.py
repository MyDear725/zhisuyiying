"""Local server tooling. Demo provisioning is explicit and only accepts a clean database."""
import argparse
import getpass
import io
import json
import os
import secrets
from contextlib import closing
from uuid import uuid4

import nibabel as nib
import numpy as np
from fastapi import UploadFile

from .. import db, private_datasets, target_volume
from ..config import get_settings
from ..segmentation_methods import ours_medsam2
from . import auth, imaging, projects, runs


def seed_demo(settings, *, preassigned=True):
    """Return one-time local credentials, never the mock password or a shared secret."""
    roles = (("admin", "项目管理员", "student"), ("student", "标注学生", "student"),
             ("reviewer", "复核研究生", "reviewer"), ("doctor", "终审医生", "doctor"))
    passwords = {uid: secrets.token_urlsafe(15) for uid, _, _ in roles}
    tid = "private_" + uuid4().hex
    with closing(db.connect(settings.db_path)) as conn:
        db.init_schema(conn)
        with db.transaction(conn):
            conn.execute("BEGIN IMMEDIATE")
            if any(conn.execute("SELECT 1 FROM " + t + " LIMIT 1").fetchone()
                   for t in ("cases", "imaging_versions", "collab_users", "imaging_private_datasets")):
                raise ValueError("演示初始化只允许空库。请指定新的数据目录，不会清理旧数据。")
            for uid, name, role in roles:
                auth.create_user(conn, uid, uid, passwords[uid], name, role, is_admin=uid == "admin")
            conn.execute(
                """INSERT INTO imaging_private_datasets(task_id,name,series,labels_json,region,created_at)
                   VALUES(?,?,'T1',?,'head',?)""",
                (tid, "协作联调 · 合成几何体", json.dumps({"0": "背景", **ours_medsam2.LABELS}), db.now_iso()),
            )

        # Exercise real RAS conversion and the image-only store with no patient files or ground truth.
        xyz = np.indices((16, 16, 16), dtype=np.float32)
        volume = np.maximum(0, 210 - 3 * ((xyz - 7) ** 2).sum(axis=0))
        image = nib.Nifti1Image(volume, np.eye(4))
        upload = UploadFile(io.BytesIO(image.to_bytes()), filename="synthetic.nii")
        sample = target_volume.register(upload, private_datasets.require_task(conn, tid), conn, settings,
                                        sample_name="合成病例 01", age_months=10)
        if preassigned:
            users = {u["user_id"]: u for u in auth.users(conn)}
            project = projects.create(conn, settings, users["admin"], dict(
                request_id="seed-project", name="影像协作练习", dataset_id=tid, task_id=tid,
                method_id=ours_medsam2.METHOD, member_ids=["student", "reviewer", "doctor"],
            ))
            a = projects.assign(conn, users["admin"], project["project_id"], dict(
                request_id="seed-assign", case_id=sample["case_id"], student_id="student",
                reviewer_id="reviewer", doctor_id="doctor",
            ))
            runs.start(conn, settings, users["student"], a["assignment_id"], dict(
                request_id="seed-start", method_id=imaging.MANUAL, expected_lock_version=0,
            ))
    return passwords


def main():
    parser = argparse.ArgumentParser(description="智溯医影 · 本地协作账号管理")
    actions = parser.add_subparsers(dest="action", required=True)
    demo = actions.add_parser("demo", help="仅限空测试库，生成四个临时账号和一份合成影像")
    demo.add_argument("--unassigned", action="store_true", help="不预建项目、工作单和初稿")
    create = actions.add_parser("user", help="为指定协作数据库创建真实本地账号")
    create.add_argument("username")
    create.add_argument("name")
    create.add_argument("role", choices=["student", "reviewer", "doctor"])
    create.add_argument("--admin", action="store_true")
    if not os.environ.get("ZSYY_DATA_DIR") or not os.environ.get("ZSYY_DB_PATH"):
        parser.error("请显式设置 ZSYY_DATA_DIR 和 ZSYY_DB_PATH，避免使用默认单机库")
    args = parser.parse_args()
    settings = get_settings()
    if args.action == "demo":
        if settings.db_path.exists() and settings.db_path.stat().st_size:
            parser.error("演示初始化仅用于新库，请指定新的测试目录")
        print("仅本机合成联调使用，随机口令只在本次显示。")
        for username, password in seed_demo(settings, preassigned=not args.unassigned).items():
            print(username, password)
        return
    password = getpass.getpass("新密码（至少 12 个字符） ")
    if len(password) < 12 or password != getpass.getpass("确认密码 "):
        parser.error("两次输入不一致或密码太短")
    with closing(db.connect(settings.db_path)) as conn:
        db.init_schema(conn)
        with db.transaction(conn):
            auth.create_user(conn, uuid4().hex, args.username, password, args.name, args.role, args.admin)
    print("协作账号已创建。该库的演示角色接口已关闭。")


if __name__ == "__main__":
    main()

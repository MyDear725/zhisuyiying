"""One web application, two version histories sharing the same image archive."""
from contextlib import closing
from dataclasses import replace
import json
import secrets
import sqlite3
from typing import Literal

import numpy as np
from pydantic import Field
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response

from . import db, imaging_routes, imaging_workspace as ws, sample_surfaces
from .collab import assignments, auth, imaging, projects, receipts, routes, runs, schemas
from .collab.errors import CollabError, CollabRoute, not_found, require_access, fail


class LocalPreview(schemas.Region):
    intent: Literal["add", "remove", "reshape"]
    edit_goal: Literal["widen", "remove_component"] | None = None
    source_edit_id: schemas.Text | None = None
    expected_lock_version: schemas.Index
    expected_revision: schemas.Index
    label_version_id: schemas.Positive


class VisionReview(schemas.Input):
    expected_lock_version: schemas.Index
    expected_revision: schemas.Index
    label_version_id: schemas.Positive
    plane: schemas.Plane
    slice_index: schemas.Index
    label_value: schemas.Positive
    box: schemas.Box | None = None
    preview_id: schemas.Text | None = None
    message: str = Field(min_length=1, max_length=240)
    previous_advice: str | None = Field(max_length=2000, default=None)
    consent_external: bool


class AcceptPreview(schemas.RevisionWrite):
    preview_id: schemas.Text
    region_ids: list[schemas.Text] = Field(min_length=1)
    manual_add: schemas.Patch | None = None
    manual_remove: schemas.Patch | None = None


class RestoreRevision(schemas.RevisionWrite):
    revision: schemas.Index
    plane: schemas.Plane
    slice_index: schemas.Index
    label_value: schemas.Positive


class VisionSetting(schemas.Input):
    enabled: bool


def team_settings(library):
    return replace(library, db_path=library.db_path.with_suffix(".team.db"))


def provision(library):
    """Explicit local bootstrap only. Do not add accounts to a populated team."""
    with closing(db.connect(team_settings(library).db_path)) as conn:
        db.init_schema(conn)
        with db.transaction(conn):
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM collab_users LIMIT 1").fetchone():
                return {}
            passwords = {}
            for uid, name in (("admin", "项目管理员"), ("student", "标注学生"),
                              ("reviewer", "复核研究生"), ("doctor", "终审医生")):
                passwords[uid] = secrets.token_urlsafe(16)
                auth.create_user(conn, uid, uid, passwords[uid], name,
                                 "student" if uid == "admin" else uid, is_admin=uid == "admin")
            return passwords


def sync_catalog(library, conn):
    # Only immutable catalog rows. No reference masks, historical edits or projects
    # from the personal workspace enter a student's assignment.
    uri = library.db_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as source, db.transaction(conn):
        source.execute("BEGIN")
        for table in ("imaging_private_datasets", "cases", "imaging_infant_samples"):
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            names = ",".join(columns)
            marks = ",".join("?" for _ in columns)
            rows = source.execute(f"SELECT {names} FROM {table}")
            conn.executemany(f"INSERT INTO {table}({names}) VALUES({marks}) ON CONFLICT DO NOTHING", rows)


def mount(app, library):
    team = team_settings(library)
    with closing(db.connect(team.db_path)) as conn:
        db.init_schema(conn)
        sync_catalog(library, conn)
        runs.recover_interrupted(conn)

    def team_conn():
        with closing(db.connect(team.db_path)) as connection:
            yield connection

    def library_access(request: Request, authorization: str | None = Header(None)):
        with closing(db.connect(team.db_path)) as conn:
            try:
                user = auth.current_user(conn, authorization)
            except CollabError as exc:
                raise HTTPException(exc.status, exc.detail) from exc
        if not user["is_admin"]:
            raise HTTPException(403, "请从工作台打开分配给你的病例")
        request.state.library_admin = True

    routes.mount(app, team_conn, lambda: team, library=library)
    router = APIRouter(prefix="/api/platform/v1", route_class=CollabRoute)

    @router.post("/projects/{project_id}/vision")
    def vision_policy(project_id: str, body: VisionSetting, authorization: str | None = Header(None),
                      conn=Depends(team_conn)):
        with ws.write(conn):
            require_access(auth.current_user(conn, authorization)["is_admin"])
            if not conn.execute("SELECT 1 FROM collab_projects WHERE project_id=?", (project_id,)).fetchone():
                not_found()
            if body.enabled:
                conn.execute("INSERT OR IGNORE INTO collab_vision_projects VALUES(?)", (project_id,))
            else:
                conn.execute("DELETE FROM collab_vision_projects WHERE project_id=?", (project_id,))
        return {"external_allowed": body.enabled}

    def review_scope(conn, authorization, aid, body):
        user = auth.current_user(conn, authorization)
        a = assignments.visible_assignment(conn, aid, user)
        require_access(assignments.can_edit(a, user))
        assignments.check_lock(a, body.model_dump())
        if (a["label_version_id"], a["revision"]) != (body.label_version_id, body.expected_revision):
            fail(409, "STALE_REVISION", "标注已更新，请重新读取")
        if isinstance(body, VisionReview):
            require_access(body.consent_external and projects.vision_allowed(conn, a["project_id"]))
        return a

    def preview_scope(a):
        # A handoff can change the operator without changing a single pixel.
        return {k: a[k] for k in ("assignment_id", "owner_id", "lock_version")}

    def checked_preview(conn, a, pid):
        row = conn.execute("SELECT context,revision FROM imaging_previews WHERE id=? AND version_id=?",
                           (pid, a["label_version_id"])).fetchone()
        if not row:
            fail(410, "INVALID_STATE", "预览已失效，请重新生成")
        ctx = json.loads(row["context"])
        if ctx.get("assignment_scope") != preview_scope(a) or row["revision"] != a["revision"]:
            fail(409, "STALE_REVISION", "预览与当前处理阶段或修订不符，请重新生成")
        return ctx

    def scoped_frame(conn, a, body):
        case, v = imaging._view(conn, team, a, body.plane, body.slice_index, body.label_value)
        task = imaging.validate_case(conn, a["dataset_id"], a["task_id"], a["case_id"])
        image = case.image_slice(body.plane, body.slice_index)
        if body.box is not None:
            ws.rect(body.box, image.shape)
        return task, v, case, image, ws.volume(conn, v["id"], body.expected_revision)

    @router.post("/assignments/{assignment_id}/preview")
    def suggest(assignment_id: str, body: LocalPreview, authorization: str | None = Header(None),
                conn=Depends(team_conn)):
        def validate():
            return review_scope(conn, authorization, assignment_id, body)

        a = validate()
        request = imaging_routes.Preview(case_id=a["case_id"], task_id=a["task_id"],
                                         **body.model_dump(exclude={"expected_lock_version"}))
        context, result = imaging_routes.suggest(request, conn, team, scoped_frame(conn, a, body))
        return ws.remember(conn, context, result, validate=validate, scope=preview_scope(a))

    @router.post("/assignments/{assignment_id}/ask")
    def ask(assignment_id: str, body: VisionReview, authorization: str | None = Header(None),
            conn=Depends(team_conn)):
        from .review_agent.vision import resolve_config

        def validate():
            return review_scope(conn, authorization, assignment_id, body)

        a = validate()
        if body.preview_id:
            checked_preview(conn, a, body.preview_id)
        request = imaging_routes.SliceQuestion(case_id=a["case_id"], task_id=a["task_id"],
                                               **body.model_dump(exclude={"expected_lock_version"}))
        with closing(db.connect(library.db_path)) as source:
            config = resolve_config(source)
        frame = scoped_frame(conn, a, body)
        validate()
        return imaging_routes.ask_about_frame(request, conn, frame, config=config, validate=validate,
                                              scope=preview_scope(a))

    @router.post("/assignments/{assignment_id}/previews/accept")
    def accept(assignment_id: str, body: AcceptPreview, authorization: str | None = Header(None),
               conn=Depends(team_conn)):
        user = auth.current_user(conn, authorization)
        data = body.model_dump(exclude_none=True)
        key = (user, "accept", assignment_id, data)
        with ws.write(conn):
            a = assignments.visible_assignment(conn, assignment_id, user)
            if previous := receipts.replay(conn, *key):
                return previous
            assignments.prepare_edit(conn, a, user, data)
            ctx = checked_preview(conn, a, body.preview_id)
            imaging._view(conn, team, a, ctx["plane"], ctx["slice_index"], ctx["label_value"])
            if len(set(body.region_ids)) != len(body.region_ids):
                fail(422, "INVALID_REGION", "不能重复选择同一区域")
            # Recompose from the saved preview, preserving the model plan and ROI protections.
            edit = ws.compose(conn, data | {"accepted_region_ids": body.region_ids})
            if not ws.save_edit(conn, edit)["edit_id"]:
                fail(422, "INVALID_REGION", "所选区域没有可保存的修改")
            conn.execute("UPDATE collab_assignments SET resume=? WHERE assignment_id=?",
                         (assignments._resume(ctx), assignment_id))
            result = assignments.view(conn, assignments.lookup(conn, assignment_id), user)
            return receipts.save(conn, *key, result)

    @router.get("/assignments/{assignment_id}/history")
    def history(assignment_id: str, authorization: str | None = Header(None), conn=Depends(team_conn)):
        conn.execute("BEGIN")
        a = assignments.visible_assignment(conn, assignment_id, auth.current_user(conn, authorization))
        if not a["label_version_id"]:
            not_found()
        return {"history": [entry for entry in ws.history(conn, a["label_version_id"])
                            if entry["revision"] <= a["revision"]]}

    @router.post("/assignments/{assignment_id}/restore")
    def restore(assignment_id: str, body: RestoreRevision, authorization: str | None = Header(None),
                conn=Depends(team_conn)):
        user = auth.current_user(conn, authorization)
        return assignments.write(conn, team, user, assignment_id, "restore", body.model_dump())

    @router.get("/assignments/{assignment_id}/export")
    def export(assignment_id: str, authorization: str | None = Header(None), conn=Depends(team_conn)):
        from .imaging_export import export_revision

        conn.execute("BEGIN")
        user = auth.current_user(conn, authorization)
        a = assignments.visible_assignment(conn, assignment_id, user)
        require_access(user["role"] == "doctor" and a["state"] == "finalized")
        signature = conn.execute(
            "SELECT label_version_id,revision FROM collab_snapshots WHERE assignment_id=? AND stage='doctor' "
            "ORDER BY rowid DESC LIMIT 1", (assignment_id,)
        ).fetchone()
        if not signature or tuple(signature) != (a["label_version_id"], a["revision"]):
            fail(409, "STALE_REVISION", "当前修订与终审快照不一致")
        task = imaging.validate_case(conn, a["dataset_id"], a["task_id"], a["case_id"])
        label = next(int(i) for i in task["labels"] if int(i) > 0)
        case, version = imaging._view(conn, team, a, "axial", 0, label)
        return Response(export_revision(conn, version, case, task), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="approved-{version["id"]}.zip"'})

    @router.get("/assignments/{assignment_id}/surface")
    def surface(assignment_id: str, source: Literal["image", "version"],
                level: float | None = Query(None, ge=0, le=100),
                label_version_id: int | None = Query(None, ge=1),
                view_revision: int | None = Query(None, ge=0),
                authorization: str | None = Header(None), conn=Depends(team_conn)):
        conn.execute("BEGIN")
        user = auth.current_user(conn, authorization)
        a = assignments.visible_assignment(conn, assignment_id, user)
        if not a["label_version_id"]:
            not_found()
        if source == "version":
            if (level is not None or label_version_id != a["label_version_id"]
                    or view_revision is None or view_revision > a["revision"]):
                not_found()
        elif label_version_id is not None or view_revision is not None:
            not_found()
        # Same image/metadata validation as the slice reader, including the source digest.
        task = imaging.validate_case(conn, a["dataset_id"], a["task_id"], a["case_id"])
        label = next(int(i) for i in task["labels"] if int(i) > 0)
        case, _ = imaging._view(conn, team, a, "axial", 0, label)
        row = conn.execute("SELECT affine_json,p_low,p_high FROM cases WHERE case_id=?", (a["case_id"],)).fetchone()
        affine = np.asarray(json.loads(row["affine_json"]), dtype=float)
        with sample_surfaces.surface_slots:
            if source == "image":
                level = sample_surfaces.DEFAULT_LEVEL if level is None else level
                meshes = sample_surfaces.image_meshes(case.image, affine, row["p_low"], row["p_high"], level)
            else:
                meshes = sample_surfaces.label_meshes(ws.volume(conn, label_version_id, view_revision), affine)
        return dict(source=source, level=level, version_id=label_version_id, revision=view_revision,
                    coordinate_system="RAS", units="mm", meshes=meshes)

    app.include_router(router)
    return library_access

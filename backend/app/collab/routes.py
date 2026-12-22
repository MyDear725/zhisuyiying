"""Public surface of collab v1, round one. All actors come from server sessions."""
from fastapi import APIRouter, BackgroundTasks, Depends, Header, Query, Request, Response

from . import assignments, auth, imaging, projects, runs, schemas as s
from .errors import CollabRoute, fail, require_access


def mount(app, conn_dep, settings_dep, *, collaboration=False, library=None):
    router = APIRouter(prefix="/api/collab/v1", tags=["第1轮"], route_class=CollabRoute)

    def actor(request: Request, authorization: str | None = Header(None), conn=Depends(conn_dep)):
        if request.method == "GET":
            # Read the version, notes and snapshots from the same SQLite snapshot.
            conn.execute("BEGIN")
        return auth.current_user(conn, authorization)

    def query(request: Request):
        allowed = {param.alias for param in request.scope["route"].dependant.query_params}
        if any(k not in allowed or len(request.query_params.getlist(k)) != 1 for k in request.query_params):
            fail(422, "INVALID_REQUEST", "查询参数未声明或重复")

    def payload(request, body):
        request.state.collab_request_id = body.request_id
        return body.model_dump(exclude_unset=True)

    @router.post("/auth/login", operation_id="login")
    def login(body: s.Login, conn=Depends(conn_dep)):
        return auth.login(conn, body.username, body.password.get_secret_value())

    @router.get("/me", operation_id="me")
    def me(response: Response, user=Depends(actor)):
        if library:
            response.headers["X-Platform"] = "integrated"
        return user

    @router.post("/auth/logout", operation_id="logout")
    def logout(authorization: str | None = Header(None), conn=Depends(conn_dep)):
        return auth.logout(conn, authorization)

    @router.get("/users", operation_id="users")
    def users(user=Depends(actor), conn=Depends(conn_dep)):
        require_access(user["is_admin"])
        return {"items": auth.users(conn)}

    @router.get("/datasets", operation_id="datasets")
    def datasets(user=Depends(actor), conn=Depends(conn_dep), settings=Depends(settings_dep)):
        if library and user["is_admin"]:
            from ..platform import sync_catalog
            conn.rollback()  # End the read snapshot before importing new catalog entries.
            sync_catalog(library, conn)
        return {"items": projects.datasets(conn, settings, user)}

    @router.get("/projects", operation_id="projects")
    def project_list(user=Depends(actor), conn=Depends(conn_dep)):
        return {"items": projects.projects(conn, user)}

    @router.post("/projects", operation_id="createProject")
    def create(request: Request, body: s.NewProject, user=Depends(actor), conn=Depends(conn_dep),
               settings=Depends(settings_dep)):
        return projects.create(conn, settings, user, payload(request, body))

    @router.get("/projects/{project_id}/cases", operation_id="samples")
    def samples(project_id: str, assigned: bool | None = None, user=Depends(actor), conn=Depends(conn_dep),
                settings=Depends(settings_dep)):
        return {"items": projects.cases(conn, settings, user, project_id, assigned)}

    @router.post("/projects/{project_id}/assignments", operation_id="assign")
    def dispatch(request: Request, project_id: str, body: s.Assign, user=Depends(actor), conn=Depends(conn_dep)):
        return projects.assign(conn, user, project_id, payload(request, body))

    @router.get("/assignments", operation_id="inbox")
    def inbox(project_id: str | None = Query(None, min_length=1), state: s.State | None = None,
              mine: bool = True, user=Depends(actor), conn=Depends(conn_dep)):
        return {"items": assignments.inbox(conn, user, mine, project_id, state)}

    @router.get("/assignments/{assignment_id}", operation_id="detail")
    def detail(assignment_id: str, user=Depends(actor), conn=Depends(conn_dep)):
        a = assignments.visible_assignment(conn, assignment_id, user)
        return assignments.view(conn, a, user)

    @router.post("/assignments/{assignment_id}/runs", operation_id="start")
    def start(request: Request, assignment_id: str, body: s.Start, background: BackgroundTasks,
              user=Depends(actor), conn=Depends(conn_dep), settings=Depends(settings_dep)):
        return runs.start(conn, settings, user, assignment_id, payload(request, body), background)

    @router.get("/assignments/{assignment_id}/runs/{run_id}", operation_id="run")
    def run(assignment_id: str, run_id: str, user=Depends(actor), conn=Depends(conn_dep)):
        return runs.status(conn, user, assignment_id, run_id)

    @router.get("/assignments/{assignment_id}/frame", operation_id="frame")
    def frame(response: Response, assignment_id: str, plane: s.Plane, slice_index: int = Query(ge=0),
              label_value: int = Query(ge=1), label_version_id: int | None = Query(None, ge=1),
              view_revision: int | None = Query(None, ge=0), include_labels: bool = False,
              user=Depends(actor), conn=Depends(conn_dep), settings=Depends(settings_dep)):
        if library:
            a = assignments.visible_assignment(conn, assignment_id, user)
            task = imaging.validate_case(conn, a["dataset_id"], a["task_id"], a["case_id"])
            if task.get("ours_t1"):
                response.headers["X-Review-Protocol"] = "infant"
        return assignments.frame(conn, settings, user, assignment_id, plane, slice_index, label_value,
                                 label_version_id, view_revision, include_labels)

    @router.post("/assignments/{assignment_id}/edits", operation_id="edit")
    def edit(request: Request, assignment_id: str, body: s.ManualEdit, user=Depends(actor),
             conn=Depends(conn_dep), settings=Depends(settings_dep)):
        return assignments.write(conn, settings, user, assignment_id, "edit", payload(request, body))

    @router.post("/assignments/{assignment_id}/notes", operation_id="note")
    def note(request: Request, assignment_id: str, body: s.NewNote, user=Depends(actor),
             conn=Depends(conn_dep), settings=Depends(settings_dep)):
        return assignments.write(conn, settings, user, assignment_id, "note", payload(request, body))

    @router.post("/assignments/{assignment_id}/transitions", operation_id="transition")
    def transition(request: Request, assignment_id: str, body: s.Transition, user=Depends(actor),
                   conn=Depends(conn_dep), settings=Depends(settings_dep)):
        return assignments.write(conn, settings, user, assignment_id, "transition", payload(request, body))

    app.include_router(router, dependencies=[Depends(query)])
    if collaboration:
        from .spec import round_one
        app.openapi_schema = round_one(router.routes)

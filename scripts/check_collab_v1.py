"""Run the first collaboration handoff through two real, isolated Uvicorn processes.

From the repository root: python scripts/check_collab_v1.py
Uses only a temporary synthetic dataset, random test credentials and IPv4 loopback.
"""
import asyncio
import base64
import json
import multiprocessing
import os
import socket
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def _run_server(listener, ready, stop):
    import uvicorn

    async def run():
        config = uvicorn.Config("app.main:app", access_log=False, log_level="error", proxy_headers=False)
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        while not task.done():
            if server.started:
                ready.set()
            if stop.is_set():
                server.should_exit = True
                break
            await asyncio.sleep(0.05)
        await task

    asyncio.run(run())


@contextmanager
def server():
    # Bind before spawning. Never discover or stop other services by port or process name.
    context = multiprocessing.get_context("spawn")
    ready, stop = context.Event(), context.Event()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{listener.getsockname()[1]}/api/collab/v1"
        child = context.Process(target=_run_server, args=(listener, ready, stop))
        child.start()
        try:
            deadline = time.monotonic() + 90
            while not ready.wait(0.1):
                if not child.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Local collaboration service failed to start")
            with httpx.Client(base_url=base, trust_env=False, timeout=30) as http:
                yield http
        finally:
            stop.set()
            child.join(15)
            if child.is_alive():
                child.terminate()
                child.join()
        if child.exitcode:
            raise RuntimeError("Local collaboration service failed to stop cleanly")


def call(http, path, body=None, *, headers=None, params=None, expected=200, verb=None):
    method = verb or ("GET" if body is None else "POST")
    response = http.request(method, path, json=body, params=params, headers=headers)
    if response.status_code != expected:
        # Never log request or response bodies, bearer tokens or passwords.
        raise AssertionError(f"{method} {path}: HTTP {response.status_code}, expected {expected}")
    return response.json()


def login(http, passwords, username):
    session = call(http, "/auth/login", dict(username=username, password=passwords[username]))
    headers = {"Authorization": "Bearer " + session["access_token"]}
    me = call(http, "/me", headers=headers)
    assert me == session["user"] and me["user_id"] == username
    return headers


def guard(assignment):
    version = assignment["version"]
    return dict(expected_lock_version=assignment["lock_version"], label_version_id=version["label_version_id"],
                expected_revision=version["revision"])


def submit(http, passwords, examples):
    call(http, "/me", expected=401)
    admin = login(http, passwords, "admin")
    student = login(http, passwords, "student")
    doctor = login(http, passwords, "doctor")
    assert len(call(http, "/users", headers=admin)["items"]) == 4
    dataset = call(http, "/datasets", headers=admin)["items"][0]
    methods = {m["method_id"] for m in dataset["methods"]}
    method = examples["createProject"]["method_id"]
    project = dict(examples["createProject"], dataset_id=dataset["dataset_id"], task_id=dataset["task_id"],
                   method_id=method if method in methods else "manual_drawing")
    call(http, "/projects", project, headers=student, expected=403)
    pid = call(http, "/projects", project, headers=admin)["project_id"]
    assert call(http, "/projects", headers=student)["items"][0]["project_id"] == pid
    project_path = f"/projects/{pid}"
    case = call(http, project_path + "/cases?assigned=false", headers=admin)["items"][0]
    allocation = dict(examples["assign"], case_id=case["case_id"])
    assigned = call(http, project_path + "/assignments", allocation, headers=admin)
    path = "/assignments/" + assigned["assignment_id"]
    assert call(http, "/assignments?mine=true", headers=student)["items"][0] == assigned
    start = dict(examples["start"], expected_lock_version=assigned["lock_version"], method_id="manual_drawing")
    run = call(http, path + "/runs", start, headers=student)
    run = call(http, path + "/runs/" + run["run_id"], headers=student)
    assert run["status"] == "ready"
    draft = call(http, path, headers=student)
    assert draft["can_edit"] and draft["version"] == run["version"]
    edit = dict(examples["edit"], **guard(draft))
    edited = call(http, path + "/edits", edit, headers=student)
    assert edited["version"]["revision"] == 1
    stale = call(http, path + "/edits", dict(edit, request_id="stale"), headers=student, expected=409)
    assert stale["code"] == "STALE_REVISION"
    note = dict(examples["note"], **guard(edited))
    noted = call(http, path + "/notes", note, headers=student)
    assert noted["notes"][0]["location"] == note["location"]
    transition = dict(examples["transition"], **guard(noted))
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(call, http, path + "/transitions", transition, headers=student) for _ in range(2)]
        sent, repeated = [r.result() for r in requests]
    assert sent == repeated and sent["state"] == "in_review" and not sent["can_edit"]
    assert sent["owner_id"] == "reviewer" and sent["version"] == edited["version"]
    call(http, path + "/edits", dict(edit, request_id="after", **guard(sent)), headers=student, expected=403)
    call(http, "/auth/logout", headers=doctor, verb="POST")
    call(http, "/me", headers=doctor, expected=401)
    return sent, note


def verify_after_restart(http, passwords, sent, note):
    reviewer = login(http, passwords, "reviewer")
    student = login(http, passwords, "student")
    assert call(http, "/assignments?mine=true", headers=student)["items"] == []
    history = call(http, "/assignments?mine=false", headers=student)["items"]
    assert history[0]["assignment_id"] == sent["assignment_id"] and not history[0]["can_edit"]
    inbox = call(http, "/assignments?mine=true", headers=reviewer)["items"]
    assert len(inbox) == 1 and inbox[0]["assignment_id"] == sent["assignment_id"]
    path = "/assignments/" + sent["assignment_id"]
    record = call(http, path, headers=reviewer)
    assert record["version"] == sent["version"]
    snapshots = [item for item in record["snapshots"] if item["stage"] == "student"]
    assert len(snapshots) == 1 and snapshots[0]["version"] == sent["version"]
    question, = record["notes"]
    assert question["version"] == sent["version"] and question["body"] == note["body"]
    assert question["location"] == note["location"]
    query = dict(question["location"], label_version_id=question["version"]["label_version_id"])
    x0, y0, x1, y1 = query.pop("box")

    def frame(**changes):
        return call(http, path + "/frame", headers=reviewer, params=query | changes)

    def pixels(image):
        mask = base64.b64decode(image["mask"], validate=True)
        assert len(mask) == image["width"] * image["height"]
        return {(i % image["width"], i // image["width"]) for i, value in enumerate(mask) if value}

    assert not pixels(frame(view_revision=0))
    query["view_revision"] = question["version"]["revision"]
    current = frame()
    expected = {(x, y) for x in range(x0, x1) for y in range(y0, y1)}
    assert len(expected) == 4 and pixels(current) == expected
    # Both coronal and axial display rows are flipped relative to the canonical RAS volume.
    for y in range(y0, y1):
        axial = frame(plane="axial", slice_index=current["height"] - 1 - y)
        assert pixels(axial) == {(x, axial["height"] - 1 - query["slice_index"]) for x in range(x0, x1)}


def main():
    if not __debug__:
        raise SystemExit("Run without -O to enable all checks")
    fixture = ROOT / "contracts/collab/v1/examples/first-round.json"
    examples = {row["operation"]: row["body"] for row in json.loads(fixture.read_text(encoding="utf-8"))
                if row["status"] == 200 and row["operation"] in {"createProject", "assign", "start", "edit", "note", "transition"}}
    with tempfile.TemporaryDirectory(prefix="zsyy-collab-") as folder:
        os.environ.update(ZSYY_DATA_DIR=folder, ZSYY_DB_PATH=str(Path(folder) / "test.db"),
                          ZSYY_FRONTEND_DIST=str(Path(folder) / "no-dist"), ZSYY_AGENT_API_KEY="",
                          PYTHONDONTWRITEBYTECODE="1")
        from app.collab.seed import seed_demo
        from app.config import get_settings

        passwords = seed_demo(get_settings(), preassigned=False)
        with server() as http:
            sent, note = submit(http, passwords, examples)
        with server() as http:
            verify_after_restart(http, passwords, sent, note)
    print("PASS collab v1 | Uvicorn restart | 1 submission | 4 pixels | same version and ROI | student read-only")


if __name__ == "__main__":
    main()

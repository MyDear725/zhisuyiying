"""Guard the documented routes and test the standalone synthetic handoff environment."""
import json
from dataclasses import replace

from fastapi.testclient import TestClient

from app.config import PROJECT_ROOT, get_settings
from test_collab_v1 import API, login, ok


def test_registered_operations_and_swagger_docs(tmp_path, monkeypatch):
    monkeypatch.setenv("ZSYY_DATA_DIR", str(tmp_path / "unused"))
    monkeypatch.setenv("ZSYY_DB_PATH", str(tmp_path / "unused/app.db"))
    monkeypatch.syspath_prepend(str(PROJECT_ROOT / "scripts"))
    from start_collab_v1 import prepare
    from app.main import create_app

    folder = tmp_path / "new-test-db"
    accounts = prepare(folder, True)
    assert prepare(folder, True) == {}  # never reset or regenerate on restart
    assert len(set(accounts.values())) == 4 and "demo-only" not in accounts.values()
    settings = replace(get_settings(), data_dir=folder, db_path=folder / "app.db")
    app = create_app(settings)
    reference = json.loads((PROJECT_ROOT / "contracts/collab/v1/openapi.json").read_text(encoding="utf8"))
    expected = {(verb, path, op["operationId"]) for path, verbs in reference["paths"].items()
                for verb, op in verbs.items() if "第1轮" in op["tags"]}
    actual = {(verb.lower(), route.path, route.operation_id) for route in app.app.routes
              if route.path.startswith(API + "/") for verb in route.methods}
    assert len(expected) == 17 and expected == actual
    with TestClient(app) as client:
        doc = ok(client.get("/openapi.json"))
        assert doc["servers"] == [{"url": "/"}]
        for method, path, operation in expected:
            assert doc["paths"][path][method]["operationId"] == operation
        assert ok(client.get("/api/health"))["status"] == "ok"
        headers = login(client, accounts, "student")
        a, = ok(client.get(API + "/assignments", headers=headers))["items"]
        assert a["state"] == "annotating"
        response = client.get(API + f'/assignments/{a["assignment_id"]}/frame', headers=headers,
                              params=dict(plane="coronal", slice_index=7, label_value=1))
        assert ok(response)["width"] == 16
        assert "no-store" in response.headers["cache-control"]
        assert client.get(API + "/assignments?actor_id=doctor", headers=headers).status_code == 422
        assert client.get(API + "/assignments?mine=true&mine=false", headers=headers).status_code == 422
        assert client.get(API + "/assignments?mine=false", headers=headers).json()["items"] == [a]

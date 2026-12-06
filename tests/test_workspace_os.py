import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from omniws import shared_log
from omniws.main import create_app
from omniws.providers.registry import Registry

from .conftest import PASSWORD, FakeProvider, make_settings


MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
    b"3 0 obj<</Type/Page/MediaBox[0 0 200 100]/Parent 2 0 R/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>endobj\n"
    b"4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
    b"5 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 50 Td (Hello Page One) Tj ET\nendstream\nendobj\n"
    b"xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000056 00000 n \n0000000111 00000 n \n0000000229 00000 n \n0000000297 00000 n \n"
    b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n391\n%%EOF\n"
)


def make_client(tmp_path: Path, **env):
    settings = make_settings(tmp_path, **env)
    app = create_app(
        settings,
        web_dist=Path("/nonexistent"),
        registry=Registry(settings, {"fake": FakeProvider("fake")}),
        agents={},
    )
    return app, settings


def test_shared_log_crud_digest_and_corrupt_line_tolerance(tmp_path):
    app, settings = make_client(tmp_path)
    # Seed a corrupt line before appending valid entries
    path = shared_log.log_path(settings.omni_data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken json\n", encoding="utf-8")

    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        created = client.post("/api/shared-log", json={
            "kind": "lesson",
            "project": "study",
            "title": "PDFは1ページずつ抽出する",
            "summary": "全文投入を避けてトークンを節約する",
            "tags": ["token", "pdf"],
        })
        assert created.status_code == 201
        entry_id = created.json()["id"]

        listed = client.get("/api/shared-log", params={"project": "study", "q": "トークン", "max_chars": 400}).json()
        assert len(listed["entries"]) == 1
        assert "PDFは1ページずつ抽出する" in listed["digest"]
        assert len(listed["digest"]) <= 400

        # Normal chat run is recorded; temporary run is not
        conv = client.post("/api/conversations", json={"mode": "chat"}).json()
        started = client.post(f"/api/conversations/{conv['id']}/messages",
                              json={"text": "要約して", "provider": "fake", "model": "fake-1"}).json()
        with client.stream("GET", f"/api/runs/{started['run_id']}/events") as stream:
            for line in stream.iter_lines():
                if '"complete"' in line:
                    break
        runs = client.get("/api/shared-log", params={"kind": "run"}).json()["entries"]
        assert any(item["title"] == "要約して" for item in runs)

        temp = client.post("/api/conversations", json={"mode": "chat", "temporary": True}).json()
        started_tmp = client.post(f"/api/conversations/{temp['id']}/messages",
                                  json={"text": "一時メモ秘密", "provider": "fake", "model": "fake-1"}).json()
        with client.stream("GET", f"/api/runs/{started_tmp['run_id']}/events") as stream:
            for line in stream.iter_lines():
                if '"complete"' in line:
                    break
        runs_after = client.get("/api/shared-log", params={"kind": "run"}).json()["entries"]
        assert not any("一時メモ秘密" in item["title"] for item in runs_after)

        assert client.delete(f"/api/shared-log/{entry_id}").status_code == 200
        assert client.delete(f"/api/shared-log/{entry_id}").status_code == 404


def test_file_upload_download_copy_search_pdf_page_and_git_flow(tmp_path):
    app, settings = make_client(tmp_path, omni_allow_file_edit=True)
    proj = settings.omni_projects_dir / "lab"
    proj.mkdir(parents=True)
    (proj / ".env").write_text("SECRET=12345\n")
    (proj / "main.py").write_text("def solve_eigen():\n    return 42\n")

    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})

        # Upload PDF and reject secret filename
        up = client.post(
            "/api/projects/lab/upload",
            files={"file": ("handout.pdf", MINIMAL_PDF, "application/pdf")},
            data={"folder": ""},
        )
        assert up.status_code == 201 and up.json()["path"] == "handout.pdf"
        blocked = client.post(
            "/api/projects/lab/upload",
            files={"file": (".env.local", b"NO=1", "text/plain")},
            data={"folder": ""},
        )
        assert blocked.status_code == 403

        # Download and copy
        dl = client.get("/api/projects/lab/download", params={"path": "handout.pdf"})
        assert dl.status_code == 200 and dl.content.startswith(b"%PDF-")
        cp = client.post("/api/projects/lab/copy", json={"path": "main.py", "to": "main-copy.py"})
        assert cp.status_code == 201 and (proj / "main-copy.py").read_text() == (proj / "main.py").read_text()

        # Non-git search finds code and hides .env
        res = client.get("/api/projects/lab/search", params={"q": "solve_eigen"}).json()
        assert any(m["path"] == "main.py" and m["line"] == 1 for m in res["matches"])
        secret_res = client.get("/api/projects/lab/search", params={"q": "SECRET"}).json()
        assert secret_res["matches"] == [] and secret_res["files"] == []

        # Single-page PDF extraction (0 LLM tokens)
        page_txt = client.get("/api/projects/lab/pdf-page", params={"path": "handout.pdf", "page": 1, "fmt": "text"})
        assert page_txt.status_code == 200 and "Hello Page One" in page_txt.json()["text"]
        page_png = client.get("/api/projects/lab/pdf-page", params={"path": "handout.pdf", "page": 1, "fmt": "png"})
        assert page_png.status_code == 200 and page_png.content.startswith(b"\x89PNG\r\n\x1a\n")

        # Git init -> modify -> stage -> commit -> log -> restore
        assert client.get("/api/projects/lab/changes").json()["is_git"] is False
        init = client.post("/api/projects/lab/git/init", json={"gitignore": True, "initial_commit": True})
        assert init.status_code == 200 and init.json()["initialized"] is True
        assert (proj / ".gitignore").is_file()

        # Modify main.py, restore it, then modify again and commit
        (proj / "main.py").write_text("def solve_eigen():\n    return 99\n")
        assert len(client.get("/api/projects/lab/changes").json()["unstaged"]) == 1
        client.post("/api/projects/lab/git/restore", json={"path": "main.py"})
        assert "return 42" in (proj / "main.py").read_text()

        (proj / "main.py").write_text("def solve_eigen():\n    return 100\n")
        staged = client.post("/api/projects/lab/git/stage", json={"paths": ["main.py"]}).json()
        assert any(item["path"] == "main.py" for item in staged["staged"])
        committed = client.post("/api/projects/lab/git/commit", json={"message": "Update eigen value"})
        assert committed.status_code == 200 and committed.json()["files"] == 1
        commits = client.get("/api/projects/lab/git/log").json()["commits"]
        assert commits[0]["subject"] == "Update eigen value"

        # Git search path also finds updated line and excludes .env
        res_git = client.get("/api/projects/lab/search", params={"q": "return 100"}).json()
        assert any(m["path"] == "main.py" for m in res_git["matches"])
        assert client.get("/api/projects/lab/search", params={"q": "SECRET"}).json()["matches"] == []

        # Shared log recorded Git init and commit
        git_logs = client.get("/api/shared-log", params={"kind": "git", "project": "lab"}).json()["entries"]
        assert any("Update eigen value" in item["title"] for item in git_logs)


def test_git_and_upload_require_file_edit_permission(tmp_path):
    app, settings = make_client(tmp_path, omni_allow_file_edit=False)
    (settings.omni_projects_dir / "ro").mkdir(parents=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        assert client.post("/api/projects/ro/git/init", json={}).status_code == 403
        assert client.post("/api/projects/ro/upload", files={"file": ("a.txt", b"hi", "text/plain")}).status_code == 403


def test_persistent_terminal_keeps_session_and_replays_scrollback(tmp_path):
    app, settings = make_client(tmp_path, omni_allow_terminal=True)
    (settings.omni_projects_dir / "app").mkdir(parents=True)
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        created = client.post("/api/projects/app/terminals", json={"title": "作業シェル"}).json()
        sid = created["id"]
        assert created["alive"] is True and created["title"] == "作業シェル"

        url = f"/api/projects/app/terminal/ws?session={sid}"
        with client.websocket_connect(url, headers={"origin": "http://testserver"}) as ws:
            ws.send_json({"type": "input", "data": "echo PERSIST_OK_42\n"})
            buf = b""
            for _ in range(20):
                buf += ws.receive_bytes()
                if b"PERSIST_OK_42" in buf:
                    break
            assert b"PERSIST_OK_42" in buf

        # Session stays alive after WS disconnect
        listed = client.get("/api/projects/app/terminals").json()["sessions"]
        assert len(listed) == 1 and listed[0]["alive"] is True

        # Reconnecting replays scrollback containing PERSIST_OK_42
        with client.websocket_connect(url, headers={"origin": "http://testserver"}) as ws:
            replay = ws.receive_bytes()
            assert b"PERSIST_OK_42" in replay

        assert client.delete(f"/api/projects/app/terminals/{sid}").status_code == 200
        assert client.get("/api/projects/app/terminals").json()["sessions"] == []
        assert not app.state.terminals


def test_scripts_discovery_execution_deny_list_and_saved_commands(tmp_path):
    app, settings = make_client(tmp_path, omni_allow_terminal=True)
    proj = settings.omni_projects_dir / "work"
    (proj / "scripts").mkdir(parents=True)
    (proj / "scripts" / "hello.sh").write_text("#!/usr/bin/env bash\necho SCRIPT_OK\n")
    (proj / "Makefile").write_text("check:\n\t@echo MAKE_OK\n")
    (proj / "package.json").write_text(json.dumps({"scripts": {"lint": "echo LINT_OK"}}))

    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": PASSWORD})
        listing = client.get("/api/projects/work/scripts").json()
        names = {item["name"] for item in listing["discovered"]}
        assert "scripts/hello.sh" in names and "make check" in names and "npm run lint" in names

        ok = client.post("/api/projects/work/scripts/run", json={"command": "bash scripts/hello.sh", "label": "hello"}).json()
        assert ok["ok"] is True and "SCRIPT_OK" in ok["output"]

        fail = client.post("/api/projects/work/scripts/run", json={"command": "echo 'Error: bad input' >&2; exit 2"}).json()
        assert fail["ok"] is False and fail["exit_code"] == 2 and "Error: bad input" in fail["error_excerpt"]

        # Shell deny list blocks dangerous commands
        denied = client.post("/api/projects/work/scripts/run", json={"command": "sudo ls"})
        assert denied.status_code == 403

        # Saved reusable commands
        saved = client.post("/api/scripts/saved", json={"name": "ステータス", "command": "pwd", "project": "work"}).json()
        assert any(item["id"] == saved["id"] for item in client.get("/api/projects/work/scripts").json()["saved"])
        assert client.delete(f"/api/scripts/saved/{saved['id']}").status_code == 200

        # Runs were logged in server-wide shared log
        script_logs = client.get("/api/shared-log", params={"kind": "script", "project": "work"}).json()["entries"]
        assert len(script_logs) >= 2


def test_omni_helper_cli_tools(tmp_path):
    helper = Path(__file__).resolve().parents[1] / "scripts" / "omni-helper.py"
    log = tmp_path / "build.log"
    log.write_text("\n".join([f"ok line {i}" for i in range(40)] + ["AssertionError: boom", "end line"]))
    out = subprocess.run([sys.executable, str(helper), "tail-errors", str(log), "--lines", "5"],
                         capture_output=True, text=True, check=True).stdout
    assert "AssertionError: boom" in out

    # Contact sheet SVG generation
    img = tmp_path / "a.svg"
    img.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>')
    sheet = tmp_path / "sheet.svg"
    subprocess.run([sys.executable, str(helper), "contact-sheet", str(sheet), str(img)], check=True)
    assert sheet.is_file() and "<svg" in sheet.read_text()

    # Shared log CLI add + read
    data_dir = tmp_path / "data"
    subprocess.run([sys.executable, str(helper), "log-add", "--data-dir", str(data_dir),
                    "--kind", "decision", "--title", "Gitを既定にする", "--summary", "履歴を残す"], check=True)
    digest = subprocess.run([sys.executable, str(helper), "log-read", "--data-dir", str(data_dir)],
                            capture_output=True, text=True, check=True).stdout
    assert "Gitを既定にする" in digest

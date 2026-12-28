"""Tests for multi-project Missions, interactive subagent chats, verification, and workflow subagent handoff."""

from __future__ import annotations

import stat
import time
from pathlib import Path

from fastapi.testclient import TestClient

from omniws.main import create_app
from omniws.providers.registry import Registry
from tests.conftest import PASSWORD, FakeProvider, make_settings, read_events


def _make_project(root: Path, name: str, *, check_exit: int = 0) -> Path:
    proj = root / name
    (proj / "scripts").mkdir(parents=True, exist_ok=True)
    script = proj / "scripts" / "check"
    script.write_text(f"#!/bin/sh\necho 'check {name}'\nexit {check_exit}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return proj


def _build_client(tmp_path: Path, *, allow_shell: bool = True, delay: float = 0.0):
    settings = make_settings(tmp_path, omni_allow_shell=allow_shell, omni_allow_terminal=allow_shell)
    projects_dir = settings.omni_projects_dir
    _make_project(projects_dir, "alpha", check_exit=0)
    _make_project(projects_dir, "beta", check_exit=1)
    fake = FakeProvider("fake", chunks=["完了しました"], delay=delay)
    reviewer = FakeProvider("other", chunks=["レビュー結果: 問題なし"])
    app = create_app(
        settings,
        web_dist=Path("/nonexistent"),
        registry=Registry(settings, {"fake": fake, "other": reviewer}),
        agents={},
    )
    return app, fake, reviewer


def test_mission_crud_subagent_chat_verify_and_notes(tmp_path):
    app, fake, reviewer = _build_client(tmp_path, allow_shell=True)
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200

        # Nonexistent project is rejected.
        bad = client.post("/api/missions", json={
            "title": "NG", "goal": "test", "agents": [{"project": "missing"}],
        })
        assert bad.status_code == 400

        # Create multi-project mission with shared contract.
        created = client.post("/api/missions", json={
            "title": "全アプリ共通認証",
            "goal": "各アプリに X-Irom-Token 検証を追加する",
            "contract": "ヘッダー名は X-Irom-Token。/api/health は除外すること。",
            "agents": [
                {"project": "alpha", "role": "reviewer", "instruction": "alpha を監査"},
                {"project": "beta", "role": "researcher", "instruction": "beta を調査"},
            ],
            "config": {
                "kind": "research",
                "coder": {"provider": "fake", "model": "m1"},
                "evaluator": {"provider": "other", "model": "m1"},
            },
        })
        assert created.status_code == 201
        mission = created.json()
        mid = mission["id"]
        assert mission["summary"]["total"] == 2
        alpha = next(a for a in mission["agents"] if a["project"] == "alpha")
        beta = next(a for a in mission["agents"] if a["project"] == "beta")

        # Update shared contract and save a space with kind="mission".
        patched = client.patch(f"/api/missions/{mid}", json={"contract": "更新された共通契約"})
        assert patched.status_code == 200
        assert patched.json()["contract"] == "更新された共通契約"
        sp = client.put("/api/spaces", json={
            "revision": 0,
            "spaces": [{"id": "s1", "name": "作業", "tabs": [{"id": "t1", "kind": "mission", "ref": mid}]}],
        })
        assert sp.status_code == 200

        # Add shared note before chatting so it gets injected into the subagent prompt.
        noted = client.post(f"/api/missions/{mid}/notes", json={
            "text": "TrustedHostMiddleware に注意",
            "project": "alpha",
            "broadcast": False,
        })
        assert noted.status_code == 201
        assert len(noted.json()["mission"]["shared_notes"]) == 1

        # Open interactive subagent chat and send first instruction -> contract & note injected!
        chat_res = client.post(f"/api/missions/{mid}/agents/{alpha['id']}/chat", json={
            "message": "現状を確認して",
            "target": {"provider": "fake", "model": "m1"},
        })
        assert chat_res.status_code == 200
        data = chat_res.json()
        assert data["delivery"] == "started"
        assert data["conversation_id"]
        if data["active_run"]:
            read_events(client, data["active_run"])
        assert fake.requests
        first_prompt = fake.requests[-1].messages[-1]["content"]
        assert "更新された共通契約" in first_prompt
        assert "TrustedHostMiddleware に注意" in first_prompt
        assert "alpha を監査" in first_prompt

        # Deterministic verification across all projects in parallel (alpha=0, beta=1).
        ver_all = client.post(f"/api/missions/{mid}/verify-all")
        assert ver_all.status_code == 200
        results = {r["project"]: r for r in ver_all.json()["results"]}
        assert results["alpha"]["ok"] is True
        assert results["beta"]["ok"] is False
        assert ver_all.json()["mission"]["summary"]["verified_ok"] == 1

        # Independent verifier/reviewer subagent spawn on beta.
        ver_one = client.post(f"/api/missions/{mid}/agents/{beta['id']}/verify", json={
            "spawn_reviewer": True,
            "note": "失敗原因を教えて",
        })
        assert ver_one.status_code == 200
        vdata = ver_one.json()
        assert vdata["verify_conversation_id"]
        assert vdata["review_started"] is True
        v_agent = next(a for a in vdata["mission"]["agents"] if a["id"] == beta["id"])
        if v_agent["verify_active_run"]:
            read_events(client, v_agent["verify_active_run"])
        assert reviewer.requests
        assert "失敗原因を教えて" in reviewer.requests[-1].messages[-1]["content"]

        # Cancel-all and delete mission cleanly.
        assert client.post(f"/api/missions/{mid}/cancel-all").status_code == 200
        assert client.delete(f"/api/missions/{mid}").status_code == 200
        assert client.get(f"/api/missions/{mid}").status_code == 404


def test_mission_live_steer_and_broadcast(tmp_path):
    app, _fake, _reviewer = _build_client(tmp_path, allow_shell=False, delay=0.15)
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        mission = client.post("/api/missions", json={
            "title": "並列調査",
            "goal": "並列で確認",
            "agents": [{"project": "alpha", "role": "researcher"}],
            "config": {"coder": {"provider": "fake", "model": "m1"}},
        }).json()
        mid = mission["id"]
        aid = mission["agents"][0]["id"]

        # Start slow chat turn, then send mid-run steer & broadcast note.
        first = client.post(f"/api/missions/{mid}/agents/{aid}/chat", json={
            "message": "最初の調査",
            "target": {"provider": "fake", "model": "m1"},
        }).json()
        assert first["active_run"]

        steer = client.post(f"/api/missions/{mid}/agents/{aid}/chat", json={"message": "追加観点も見て"})
        assert steer.status_code == 200
        assert steer.json()["delivery"] in ("queued", "delivered")

        bcast = client.post(f"/api/missions/{mid}/notes", json={"text": "全体共有事項", "broadcast": True})
        assert bcast.status_code == 201
        assert len(bcast.json()["broadcasted"]) == 1

        # Kill switch cancels the active run.
        stopped = client.post(f"/api/missions/{mid}/cancel-all")
        assert stopped.status_code == 200
        assert stopped.json()["cancelled_runs"] >= 1


def test_workflow_subagent_handoff(tmp_path):
    app, fake, reviewer = _build_client(tmp_path, allow_shell=False)
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        wf = client.post("/api/workflows", json={
            "kind": "research",
            "project": "alpha",
            "goal": "構成を調べる",
            "coder": {"provider": "fake", "model": "m1"},
            "planner": {"provider": "fake", "model": "m1"},
        })
        assert wf.status_code == 202
        wf_id = wf.json()["id"]
        # Wait briefly for fast research workflow to finish or stabilize.
        for _ in range(30):
            st = client.get(f"/api/workflows/{wf_id}").json()["status"]
            if st in ("complete", "failed", "cancelled"):
                break
            time.sleep(0.05)

        # Open an interactive reviewer subagent conversation seeded with the workflow context.
        handoff = client.post(f"/api/workflows/{wf_id}/subagent", json={
            "role": "reviewer",
            "message": "漏れがないか検証してください",
            "target": {"provider": "other", "model": "m1"},
        })
        assert handoff.status_code == 201
        body = handoff.json()
        assert body["project"] == "alpha"
        assert body["started"] is True
        assert "構成を調べる" in body["prompt"]
        assert client.get(f"/api/conversations/{body['conversation_id']}").status_code == 200

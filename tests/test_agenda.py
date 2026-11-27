from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest

from omniws.db import MIGRATIONS, make_engine
from omniws.main import create_app
from .conftest import PASSWORD, make_settings


def event(**changes):
    return {"kind": "event", "title": " 読み合わせ ", "revision": 0, "day": "2026-12-01",
            "time": "07:30", "zone": "Asia/Tokyo", "done": False} | changes


def test_lost_responses_and_concurrent_editors(client):
    url = f"/api/agenda/{uuid4()}"
    original = event()
    item = client.put(url, json=original).json()
    assert item["revision"] == 1 and item["title"] == "読み合わせ"
    assert datetime.fromtimestamp(item["starts_at"] / 1000, timezone.utc).isoformat() == "2026-11-30T22:30:00+00:00"
    assert client.put(url, json=original).json() == item
    changes = [event(revision=1, time=time) for time in ("09:00", "23:30")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda body: client.put(url, json=body), changes))
    assert sorted(r.status_code for r in responses) == [200, 409]
    winner = next(i for i, r in enumerate(responses) if r.is_success)
    saved = responses[winner].json()
    assert saved["revision"] == 2
    assert client.put(url, json=changes[winner]).json() == saved
    assert client.put(url, json=original).status_code == 409
    assert client.get("/api/agenda").json() == [saved]


def test_delete_only_the_version_seen_and_retry_safely(client):
    url = f"/api/agenda/{uuid4()}"
    client.put(url, json=event())
    edited = client.put(url, json=event(revision=1, title="時間を変えた")).json()
    # Another device saw revision 1: the newer edit is kept
    assert client.delete(url, params={"revision": 1}).status_code == 409
    assert client.get("/api/agenda").json() == [edited]
    assert client.delete(url, params={"revision": 2}).json() == {"ok": True}
    assert client.get("/api/agenda").json() == []
    assert client.delete(url, params={"revision": 2}).json() == {"ok": True}  # a retry after a lost response
    assert client.delete(url, params={"revision": 0}).status_code == 422
    assert client.delete("/api/agenda/not-an-id", params={"revision": 1}).status_code == 422


@pytest.mark.parametrize("changes", [
    {"day": "2026-02-30"}, {"day": ""}, {"time": "24:00"}, {"title": "   "}, {"zone": "Unknown"},
    {"day": "2026-03-08", "time": "02:15", "zone": "America/New_York"}, {"kind": "task"}, {"done": True},
])
def test_rejects_invalid_entry(client, changes):
    assert client.put(f"/api/agenda/{uuid4()}", json=event(**changes)).status_code == 422
    assert client.get("/api/agenda").json() == []


def test_upgrades_existing_db_and_survives_restart(tmp_path):
    settings = make_settings(tmp_path)
    engine = make_engine(settings.omni_data_dir)
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0008")
        conn.exec_driver_sql("CREATE TABLE upgrade_marker (value TEXT)")
        conn.exec_driver_sql("INSERT INTO upgrade_marker VALUES ('既存のデータ')")
    engine.dispose()
    path = f"/api/agenda/{uuid4()}"
    task = event(kind="task", title="メモを確認", day="", time="", zone="")
    for first in (True, False):
        with TestClient(create_app(settings, web_dist=Path("/nonexistent"), agents={})) as client:
            assert client.get("/api/agenda").status_code == 401
            assert client.put(path, json=task).status_code == 401
            assert client.post("/api/auth/login", json={"password": PASSWORD}).is_success
            if first:
                assert client.put(path, json=task).json()["starts_at"] is None
                assert client.put(path, json=task | {"revision": 1, "done": True}).is_success
                day_event = client.put(f"/api/agenda/{uuid4()}", json=event(time="", zone="")).json()
                assert day_event["day"] == "2026-12-01" and day_event["starts_at"] is None
            else:
                saved = client.get("/api/agenda").json()
                assert len(saved) == 2
                assert next(i for i in saved if i["kind"] == "task")["done"] is True
                assert client.put(path, json=task | {"revision": 2}).json()["done"] is False
    engine = make_engine(settings.omni_data_dir)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT value FROM upgrade_marker").scalar_one() == "既存のデータ"
    engine.dispose()

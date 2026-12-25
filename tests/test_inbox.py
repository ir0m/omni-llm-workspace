import time

import pytest

from .conftest import FakeProvider, read_events
from .test_agents import FREE, code_client, follow  # noqa: F401  (code_client is a fixture)

EMPTY = {"approvals": [], "working": [], "graphs": []}


@pytest.fixture
def providers():
    return {"fake": FakeProvider("fake", chunks=["ゆっくり"] * 40, delay=0.05)}


def wait_for(client, predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while True:
        data = client.get("/api/inbox").json()
        if predicate(data) or time.monotonic() > deadline:
            return data
        time.sleep(0.05)


def test_inbox_lists_an_agent_waiting_for_approval_until_it_is_answered(code_client):
    client = code_client
    assert client.get("/api/inbox").json() == EMPTY
    conversation = client.post("/api/conversations", json={
        "mode": "code", "project": "app", "title": "承認の確認", "approval_mode": "ask"}).json()
    started = client.post(f"/api/conversations/{conversation['id']}/messages",
                          json={"text": "hello.txt を作って", "provider": FREE, "model": "opencode/alpha-free"}).json()
    data = wait_for(client, lambda current: current["approvals"])
    assert len(data["approvals"]) == 1
    item = data["approvals"][0]
    assert item["conversation_id"] == conversation["id"] and item["conversation_title"] == "承認の確認"
    assert item["project"] == "app" and item["mode"] == "code" and item["run_id"] == started["run_id"]
    assert item["kind"] == "edit" and item["request_id"] and "+hi" in item["diff"]
    assert data["working"] == []  # a run waiting for an answer is listed once, as an approval
    follow(client, started["run_id"])  # allows what is left
    assert client.get("/api/inbox").json() == EMPTY


def test_inbox_lists_a_reply_in_progress_as_working(client):
    conversation = client.post("/api/conversations", json={"title": "長い返答"}).json()
    started = client.post(f"/api/conversations/{conversation['id']}/messages",
                          json={"text": "x", "provider": "fake", "model": "m1"}).json()
    data = wait_for(client, lambda current: current["working"])
    assert data["approvals"] == []
    assert data["working"] == [{"conversation_id": conversation["id"], "conversation_title": "長い返答",
                                "project": None, "mode": "chat", "run_id": started["run_id"]}]
    read_events(client, started["run_id"])
    assert client.get("/api/inbox").json() == EMPTY


def test_inbox_needs_sign_in(client):
    client.post("/api/auth/logout")
    assert client.get("/api/inbox").status_code == 401

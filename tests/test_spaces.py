"""Spaces and tabs are shared by every device; a stale screen must not overwrite a newer change."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from omniws.main import create_app

from .conftest import PASSWORD, make_settings


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(make_settings(tmp_path), web_dist=Path("/nonexistent"), agents={})) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        yield client


def space(name="作業", tabs=()):
    return {"id": f"s-{name}", "name": name, "color": "indigo", "tabs": list(tabs)}


def test_spaces_keep_tabs_of_different_projects(client):
    assert client.get("/api/spaces").json() == {"revision": 0, "spaces": []}
    mixed = space(tabs=[
        {"id": "t1", "kind": "chat", "project": "app", "ref": "c1"},
        {"id": "t2", "kind": "file", "project": "work/site", "ref": "docs/a.pdf", "name": "読む資料"},
        {"id": "t3", "kind": "start", "project": None, "ref": None},
    ])
    assert client.put("/api/spaces", json={"revision": 0, "spaces": [mixed]}).json() == {"revision": 1}
    assert client.get("/api/spaces").json() == {"revision": 1, "spaces": [mixed]}


def test_spaces_keep_folders(client):
    tab = {"id": "t1", "kind": "chat", "project": "app", "ref": "c1", "folder": "f1"}
    folders = [{"id": "f1", "name": "調査"}, {"id": "f2", "name": "空"}]
    with_folders = {**space(tabs=[tab]), "folders": folders}
    assert client.put("/api/spaces", json={"revision": 0, "spaces": [with_folders]}).status_code == 200
    assert client.get("/api/spaces").json()["spaces"] == [with_folders]
    for bad in ([folders[0], folders[0]], [{"id": "f3", "name": ""}], [{**folders[0], "open": True}]):
        assert client.put("/api/spaces", json={"revision": 1, "spaces": [{**with_folders, "folders": bad}]}).status_code == 422
    assert client.get("/api/spaces").json()["revision"] == 1


def test_a_stale_screen_does_not_overwrite(client):
    assert client.put("/api/spaces", json={"revision": 0, "spaces": [space("A")]}).status_code == 200
    assert client.put("/api/spaces", json={"revision": 0, "spaces": [space("B")]}).status_code == 409
    assert client.get("/api/spaces").json()["spaces"][0]["name"] == "A"


def test_bad_spaces_are_refused(client):
    tab = {"id": "t", "kind": "chat", "project": None, "ref": None}
    for spaces in ([], [space("A"), space("A")], [space(tabs=[tab, tab])], [space(tabs=[{**tab, "kind": "x"}])], [space("")]):
        assert client.put("/api/spaces", json={"revision": 0, "spaces": spaces}).status_code == 422
    assert client.get("/api/spaces").json()["revision"] == 0


def test_spaces_need_a_login(tmp_path):
    with TestClient(create_app(make_settings(tmp_path), web_dist=Path("/nonexistent"), agents={})) as client:
        assert client.get("/api/spaces").status_code == 401
        assert client.put("/api/spaces", json={"revision": 0, "spaces": [space()]}).status_code == 401

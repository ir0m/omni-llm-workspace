"""The user's spaces and their tabs, kept on the server so every device shows the same ones.

How tabs are split on the screen depends on the device, so that part stays in the browser.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import app_settings

SPACES_KEY = "spaces"
router = APIRouter(prefix="/api/spaces")


class TabBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    kind: Literal["start", "chat", "graph", "mission", "file", "git", "terminal", "commands"]
    project: str | None = Field(default=None, max_length=400)
    # The conversation, file path or graph run the tab shows
    ref: str | None = Field(default=None, max_length=4096)
    # Given by the user; without it the tab is named after what it shows
    name: str | None = Field(default=None, max_length=60)
    # One of the folders of its space
    folder: str | None = Field(default=None, max_length=64)


class FolderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=60)


class SpaceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=60)
    color: str = Field(default="indigo", max_length=20)
    tabs: list[TabBody] = Field(default_factory=list, max_length=200)
    folders: list[FolderBody] = Field(default_factory=list, max_length=100)


class SpacesBody(BaseModel):
    revision: int = Field(ge=0)
    spaces: list[SpaceBody] = Field(min_length=1, max_length=50)


@router.get("")
def read_spaces(request: Request):
    with request.app.state.sessions() as session:
        return app_settings.read(session, SPACES_KEY, {"revision": 0, "spaces": []})


@router.put("")
def save_spaces(body: SpacesBody, request: Request):
    """`revision` is the one the change is based on: another device's newer change is never overwritten."""
    ids = [space.id for space in body.spaces]
    tabs = [tab.id for space in body.spaces for tab in space.tabs]
    folders = [folder.id for space in body.spaces for folder in space.folders]
    if any(len(set(group)) != len(group) for group in (ids, tabs, folders)):
        raise HTTPException(status_code=422, detail="スペース・フォルダ・タブの ID が重複しています")
    with request.app.state.spaces_lock, request.app.state.sessions.begin() as session:
        current = app_settings.read(session, SPACES_KEY, {"revision": 0})["revision"]
        if body.revision != current:
            raise HTTPException(status_code=409, detail="別の画面でスペースが変更されています")
        app_settings.write(session, SPACES_KEY, {"revision": current + 1, "spaces": [space.model_dump(exclude_unset=True) for space in body.spaces]})
    return {"revision": current + 1}

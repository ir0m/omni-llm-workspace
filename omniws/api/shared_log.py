"""HTTP API for the server-wide shared activity and knowledge ledger."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import shared_log

router = APIRouter(prefix="/api/shared-log")


class NewLogEntry(BaseModel):
    kind: Literal["note", "decision", "lesson"] = "note"
    title: str = Field(min_length=1, max_length=240)
    summary: str = Field(default="", max_length=1200)
    project: str | None = Field(default=None, max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=12)


@router.get("")
async def list_entries(
    request: Request,
    project: str | None = Query(default=None, max_length=200),
    kind: str | None = Query(default=None, max_length=32),
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=40, ge=1, le=200),
    max_chars: int = Query(default=2400, ge=200, le=12000),
):
    data_dir = request.app.state.settings.omni_data_dir
    entries = await run_in_threadpool(shared_log.query, data_dir, project=project, kind=kind, q=q, limit=limit)
    return {"entries": entries, "digest": shared_log.compact_markdown(entries, max_chars=max_chars)}


@router.post("", status_code=201)
async def create_entry(body: NewLogEntry, request: Request):
    data_dir = request.app.state.settings.omni_data_dir
    return await run_in_threadpool(
        shared_log.append,
        data_dir,
        kind=body.kind,
        title=body.title,
        summary=body.summary,
        project=body.project,
        source="user",
        tags=body.tags,
    )


@router.delete("/{entry_id}")
async def remove_entry(entry_id: str, request: Request):
    data_dir = request.app.state.settings.omni_data_dir
    removed = await run_in_threadpool(shared_log.delete, data_dir, entry_id)
    if not removed:
        raise HTTPException(status_code=404, detail="entry_not_found")
    return {"ok": True}

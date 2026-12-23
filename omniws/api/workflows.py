"""HTTP / SSE API for durable graph workflows (Verify-Fix, Plan-Code-Review, Parallel Fan-out)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import app_settings, projects
from ..engine.harness import VERIFY_CONTRACTS_KEY
from ..engine.presets import PRESET_CATALOG

HEARTBEAT_SECONDS = 15
router = APIRouter(prefix="/api/workflows")


def _sse(event_id: int, name: str, data: dict[str, Any]) -> str:
    return f"id: {event_id}\nevent: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ModelTargetBody(BaseModel):
    provider: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=200)
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None


class CreateWorkflowBody(BaseModel):
    kind: Literal["verify-fix", "plan-code-review", "parallel-fanout"]
    project: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)
    goal: str = Field(default="", max_length=100_000)
    tasks: list[str] = Field(default_factory=list, max_length=20)
    coder: ModelTargetBody
    planner: ModelTargetBody | None = None
    evaluator: ModelTargetBody | None = None
    verify_command: str | None = Field(default=None, max_length=2000)
    verify_timeout: int = Field(default=60, ge=5, le=300)
    max_attempts: int = Field(default=3, ge=1, le=20)
    max_review_rounds: int = Field(default=2, ge=1, le=4)
    max_parallel: int = Field(default=2, ge=1, le=10)
    use_worktree: bool = False
    approval_mode: Literal["ask", "auto_edit", "auto"] | None = None
    conversation_id: str | None = Field(default=None, max_length=36)


class GateDecisionBody(BaseModel):
    decision: Literal["approve", "revise", "reject"]
    comment: str = Field(default="", max_length=8000)


@router.get("/presets")
def list_presets():
    return {"presets": PRESET_CATALOG}


@router.get("")
async def list_workflows(request: Request, project: str | None = None, limit: int = 40):
    bounded = max(1, min(limit, 100))
    items = await run_in_threadpool(request.app.state.workflows.list, project=project, limit=bounded)
    return {"workflows": [item.to_dict(include_steps=True) for item in items]}


@router.post("", status_code=202)
async def create_workflow(body: CreateWorkflowBody, request: Request):
    state = request.app.state
    if not projects.exists(state.settings.omni_projects_dir, body.project):
        raise HTTPException(status_code=400, detail="プロジェクトが見つかりません")
    if body.kind == "parallel-fanout":
        clean_tasks = [t.strip() for t in body.tasks if t.strip()]
        if not clean_tasks:
            raise HTTPException(status_code=400, detail="並列実行するタスクを1件以上入力してください")
    elif not body.goal.strip():
        raise HTTPException(status_code=400, detail="目標・指示を入力してください")

    # Fill verify_command from the project's saved VerifyContract when omitted.
    verify_command = (body.verify_command or "").strip() or None
    verify_timeout = body.verify_timeout
    if verify_command is None:
        def load_saved_contract():
            with state.sessions() as session:
                contracts = app_settings.read(session, VERIFY_CONTRACTS_KEY, {})
                return contracts.get(body.project) if isinstance(contracts, dict) else None

        saved = await run_in_threadpool(load_saved_contract)
        if isinstance(saved, dict) and saved.get("command"):
            verify_command = str(saved["command"])
            verify_timeout = int(saved.get("timeout") or verify_timeout)

    tasks = [task.strip() for task in body.tasks if task.strip()]
    asked = body.goal.strip() or (tasks[0] if tasks else body.kind)
    more = f"（ほか {len(tasks) - 1} 件）" if not body.goal.strip() and len(tasks) > 1 else ""
    title = body.title.strip() or asked.splitlines()[0][:100] + more
    config: dict[str, Any] = {
        "goal": body.goal.strip(),
        "tasks": [t.strip() for t in body.tasks if t.strip()],
        "coder": body.coder.model_dump(),
        "planner": body.planner.model_dump() if body.planner else None,
        "evaluator": body.evaluator.model_dump() if body.evaluator else None,
        "verify_command": verify_command,
        "verify_timeout": verify_timeout,
        "max_attempts": body.max_attempts,
        "max_review_rounds": body.max_review_rounds,
        "max_parallel": body.max_parallel,
        "use_worktree": body.use_worktree,
        "approval_mode": body.approval_mode,
    }
    snap = state.workflows.create_and_start(
        kind=body.kind,
        title=title,
        project=body.project,
        config=config,
        conversation_id=body.conversation_id,
    )
    return snap.to_dict(include_steps=True)


@router.get("/{workflow_id}")
async def get_workflow(workflow_id: str, request: Request):
    snap = await run_in_threadpool(request.app.state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    return snap.to_dict(include_steps=True)


@router.get("/{workflow_id}/events")
async def workflow_events(workflow_id: str, request: Request, after: int = 0):
    snap = await run_in_threadpool(request.app.state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    last_seen = request.headers.get("last-event-id")
    start = int(last_seen) if last_seen and last_seen.isdigit() else after

    async def stream() -> AsyncIterator[str]:
        events = request.app.state.workflows.subscribe(workflow_id, start).__aiter__()
        pending = asyncio.ensure_future(events.__anext__())
        try:
            while True:
                done, _ = await asyncio.wait({pending}, timeout=HEARTBEAT_SECONDS)
                if not done:
                    yield ": keep-alive\n\n"
                    continue
                try:
                    event_id, name, data = pending.result()
                except StopAsyncIteration:
                    return
                yield _sse(event_id, name, data)
                pending = asyncio.ensure_future(events.__anext__())
        finally:
            pending.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{workflow_id}/gate")
async def answer_gate(workflow_id: str, body: GateDecisionBody, request: Request):
    snap = await run_in_threadpool(request.app.state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    if snap.status != "waiting_approval":
        raise HTTPException(status_code=409, detail="このワークフローは承認待ちではありません")
    try:
        resumed = request.app.state.workflows.resume(
            workflow_id,
            resume_input={"decision": body.decision, "comment": body.comment.strip()},
        )
    except RuntimeError:
        raise HTTPException(status_code=409, detail="ワークフローはすでに実行中です")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return resumed.to_dict(include_steps=True)


@router.post("/{workflow_id}/resume")
async def resume_workflow(workflow_id: str, request: Request):
    snap = await run_in_threadpool(request.app.state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    if snap.status == "waiting_approval":
        raise HTTPException(status_code=409, detail="承認待ちは /gate から回答してください")
    try:
        resumed = request.app.state.workflows.resume(workflow_id)
    except RuntimeError:
        raise HTTPException(status_code=409, detail="ワークフローはすでに実行中です")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return resumed.to_dict(include_steps=True)


@router.post("/{workflow_id}/cancel")
async def cancel_workflow(workflow_id: str, request: Request):
    snap = await run_in_threadpool(request.app.state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    return {"cancelled": request.app.state.workflows.cancel(workflow_id)}

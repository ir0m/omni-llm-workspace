"""HTTP / SSE API for durable graph workflows (Verify-Fix, Plan-Code-Review, Parallel Fan-out)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import app_settings, checkpoints, project_context, projects, routing
from ..agents import policy
from ..agents.base import Decision
from ..db import now_ms
from ..engine.harness import VERIFY_CONTRACTS_KEY
from ..engine.presets import PRESET_CATALOG
from ..engine.router import can_check
from ..models import Conversation
from . import conversations, worktrees

HEARTBEAT_SECONDS = 15
router = APIRouter(prefix="/api/workflows")


def _sse(event_id: int, name: str, data: dict[str, Any]) -> str:
    return f"id: {event_id}\nevent: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


Gate = Literal["plan_gate", "finish_gate"]


class ModelTargetBody(BaseModel):
    provider: str = Field(min_length=1, max_length=60)
    model: str = Field(min_length=1, max_length=200)
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None


class AllowRule(BaseModel):
    """What runs without asking: commands by how they start, or an "always allow" given during the run."""
    kind: str = Field(min_length=1, max_length=40)
    prefix: str | None = Field(default=None, max_length=200)
    outside: bool | None = None
    tool: str | None = Field(default=None, max_length=200)


def allowed(rules: list[AllowRule], known: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Commands can be added; anything else only comes from an answer to a request, so here it can only stay or go."""
    result: list[dict[str, Any]] = []
    for rule in rules:
        value = rule.model_dump(exclude_none=True)
        if rule.kind == "execute":
            prefix = " ".join((rule.prefix or "").split())
            if not prefix or "\n" in (rule.prefix or "").strip() or not policy.is_simple(prefix):
                raise HTTPException(status_code=400, detail="許可するコマンドには ; & | > < ` $( や改行を含められません")
            value = {"kind": "execute", "prefix": prefix}
        elif value not in known:
            raise HTTPException(status_code=400, detail="コマンド以外の許可は、実行中の確認からだけ追加できます")
        if value not in result:
            result.append(value)
    return result


class CreateWorkflowBody(BaseModel):
    kind: Literal["verify-fix", "plan-code-review", "parallel-fanout", "research"]
    project: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)
    goal: str = Field(default="", max_length=100_000)
    tasks: list[str] = Field(default_factory=list, max_length=20)
    coder: ModelTargetBody
    planner: ModelTargetBody | None = None
    evaluator: ModelTargetBody | None = None
    verifier: ModelTargetBody | None = None  # tries the work out before the review; without one that step is skipped
    verify_command: str | None = Field(default=None, max_length=2000)
    verify_timeout: int = Field(default=60, ge=5, le=300)
    max_attempts: int = Field(default=3, ge=1, le=20)
    max_review_rounds: int = Field(default=2, ge=1, le=4)
    # A file of the project a review also judges by; without one the project's saved one, "" for none
    rubric_path: str | None = Field(default=None, max_length=400)
    review_parts: bool = False  # correctness, safety and tests by a review each, at the same time
    max_parallel: int = Field(default=2, ge=1, le=10)
    use_worktree: bool = False
    auto_commit: bool = True  # what the graph changed, once it is approved (or has passed its check)
    approval_mode: Literal["ask", "auto_edit", "auto"] | None = None
    # The gates that pass by themselves when their conditions are met
    auto_approve: list[Gate] = Field(default_factory=list, max_length=2)
    allow_rules: list[AllowRule] = Field(default_factory=list, max_length=50)
    conversation_id: str | None = Field(default=None, max_length=36)


class PermissionsBody(BaseModel):
    approval_mode: Literal["ask", "auto_edit", "auto"] | None = None
    auto_approve: list[Gate] | None = Field(default=None, max_length=2)
    allow_rules: list[AllowRule] | None = Field(default=None, max_length=50)


class AnswerBody(BaseModel):
    outcome: Literal["allow", "allow_always", "deny"]
    message: str | None = Field(default=None, max_length=4000)


class RestoreBody(BaseModel):
    project: str = Field(min_length=1, max_length=200)  # the copy
    checkpoint: str = Field(min_length=1, max_length=64)  # the id of a turn, or of the last step back
    label: str = Field(default="", max_length=200)


class GateDecisionBody(BaseModel):
    decision: Literal["approve", "revise", "reject"]
    comment: str = Field(default="", max_length=8000)


class SubagentHandoffBody(BaseModel):
    role: Literal["implementer", "verifier", "reviewer"] = "implementer"
    node_id: str | None = Field(default=None, max_length=80)
    message: str = Field(default="", max_length=100_000)
    target: ModelTargetBody | None = None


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

    if body.kind == "plan-code-review":
        # Better told now than after the work is done: the routing never lets a model check its own work
        modes = {mode for mode, target in (("chat", body.evaluator or body.coder), ("code", body.verifier)) if target and target.provider == routing.ROUTER}
        if modes:
            known, preferences = await routing.candidates(state), await routing.config(state)
            author = None if body.coder.provider == routing.ROUTER else body.coder.model
            unknown = body.coder.provider != routing.ROUTER and routing.is_open(body.coder.provider, body.coder.model)
            if unknown:
                raise HTTPException(status_code=400, detail="実装するモデルが OpenRouter 任せだと、確認の担当を別のモデルにできるか分かりません。実装するモデルを指定するか、確認の担当を直接選んでください")
            if not all(can_check(known, preferences, mode, author) for mode in modes):
                raise HTTPException(status_code=400, detail="自動ルーティングでの確認には、実装とは別のモデルが必要です。使えるモデルを増やすか、担当を直接選んでください")

    # What the request leaves out comes from the project's saved VerifyContract.
    def load_saved_contract():
        with state.sessions() as session:
            contracts = app_settings.read(session, VERIFY_CONTRACTS_KEY, {})
            return contracts.get(body.project) if isinstance(contracts, dict) else None

    saved = await run_in_threadpool(load_saved_contract)
    saved = saved if isinstance(saved, dict) else {}
    verify_command = (body.verify_command or "").strip() or None
    verify_timeout = body.verify_timeout
    if verify_command is None and saved.get("command"):
        verify_command = str(saved["command"])
        verify_timeout = int(saved.get("timeout") or verify_timeout)
    rubric_path = (saved.get("rubric_path") if body.rubric_path is None else body.rubric_path.strip()) or None
    if body.kind != "plan-code-review":
        rubric_path = None
    elif rubric_path and body.rubric_path is not None:
        root = projects.project_path(state.settings.omni_projects_dir, body.project).resolve()
        if not await run_in_threadpool(project_context.text, root, rubric_path, state.settings):
            raise HTTPException(status_code=400, detail=f"レビュー基準のファイルを読めません: {rubric_path}")

    tasks = [task.strip() for task in body.tasks if task.strip()]
    asked = body.goal.strip() or (tasks[0] if tasks else body.kind)
    more = f"（ほか {len(tasks) - 1} 件）" if not body.goal.strip() and len(tasks) > 1 else ""
    title = body.title.strip() or asked.splitlines()[0][:100] + more
    if body.kind == "research":
        verify_command = None  # it only reads
    config: dict[str, Any] = {
        "goal": body.goal.strip(),
        "tasks": [t.strip() for t in body.tasks if t.strip()],
        "coder": body.coder.model_dump(),
        "planner": body.planner.model_dump() if body.planner else None,
        "evaluator": body.evaluator.model_dump() if body.evaluator else None,
        "verifier": body.verifier.model_dump() if body.verifier and body.kind == "plan-code-review" else None,
        "verify_command": verify_command,
        "verify_timeout": verify_timeout,
        "max_attempts": body.max_attempts,
        "max_review_rounds": body.max_review_rounds,
        "rubric_path": rubric_path,
        "review_parts": body.review_parts,
        "max_parallel": body.max_parallel,
        "use_worktree": body.use_worktree and body.kind != "research",
        "auto_commit": body.auto_commit and body.kind != "research",
        "approval_mode": policy.clamp(body.approval_mode, state.settings),
        "auto_approve": body.auto_approve,
        "allow_rules": allowed(body.allow_rules, []),
    }
    try:
        snap = state.workflows.create_and_start(
            kind=body.kind,
            title=title,
            project=body.project,
            config=config,
            conversation_id=body.conversation_id,
        )
    except ValueError as exc:  # another graph is at work in this folder
        raise HTTPException(status_code=409, detail=str(exc)) from exc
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


@router.get("/{workflow_id}/output")
async def workflow_output(workflow_id: str, request: Request):
    """Every turn of the models (text, thoughts, edits, commands, decisions) and every check, oldest first."""
    if await run_in_threadpool(request.app.state.workflows.get, workflow_id) is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    return {"entries": await run_in_threadpool(request.app.state.workflows.output, workflow_id)}


@router.put("/{workflow_id}/permissions")
async def set_permissions(workflow_id: str, body: PermissionsBody, request: Request):
    workflows = request.app.state.workflows
    snap = await run_in_threadpool(workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    if snap.status in ("complete", "failed", "cancelled"):
        raise HTTPException(status_code=409, detail="終わったグラフの権限は変更できません")
    rules = None if body.allow_rules is None else allowed(body.allow_rules, snap.config.get("allow_rules") or [])
    try:
        changed = workflows.set_permissions(workflow_id, approval_mode=body.approval_mode, auto_approve=body.auto_approve, allow_rules=rules)
    except (RuntimeError, ValueError):  # its gate was answered at the same moment
        raise HTTPException(status_code=409, detail="状態が変わりました。もう一度お試しください")
    return changed.to_dict(include_steps=True)


@router.post("/{workflow_id}/permissions/{request_id}")
async def answer_permission(workflow_id: str, request_id: str, body: AnswerBody, request: Request):
    """The answer to an operation an agent asks for. "allow_always" is remembered for this run."""
    if not request.app.state.workflows.answer(workflow_id, request_id, Decision(body.outcome, body.message)):
        raise HTTPException(status_code=404, detail="request_not_found")
    return {"ok": True}


@router.post("/{workflow_id}/gate")
async def answer_gate(workflow_id: str, body: GateDecisionBody, request: Request):
    snap = await run_in_threadpool(request.app.state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    if snap.status != "waiting_approval":
        raise HTTPException(status_code=409, detail="このワークフローは承認待ちではありません")
    if body.decision not in ((snap.pending_gate or {}).get("options") or [body.decision]):
        raise HTTPException(status_code=409, detail="この確認では選べない回答です")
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


@router.post("/{workflow_id}/restore")
async def restore_copy(workflow_id: str, body: RestoreBody, request: Request):
    """Turns a working copy back to how it was before a turn (or before the last such step back)."""
    state = request.app.state
    workflows = state.workflows
    snap = await run_in_threadpool(workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    undo = str(uuid.uuid4())

    def turn_back():
        worktrees.check_write(state, "git reset --hard")
        record = worktrees.read_record(state, body.project)
        if record["source"] != snap.project:
            raise HTTPException(status_code=404, detail="この実行の作業コピーではありません")
        worktrees.check_idle(state, body.project)
        if workflows.busy_in(body.project):
            raise HTTPException(status_code=409, detail="この作業コピーでグラフを実行中です")
        _source, child = worktrees.managed(state, body.project, record)
        try:
            checkpoints.restore(child.root, record["branch"], workflow_id, body.checkpoint, undo, body.project, state.settings)
        except checkpoints.CheckpointError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return workflows.restored(workflow_id, body.project, body.checkpoint, undo, body.label.strip())

    async with state.worktree_lock, state.external_sessions.lock:
        if workflows.active(workflow_id) or workflow_id in workflows.restoring:
            raise HTTPException(status_code=409, detail="実行中は戻せません。停止するか、終わってから戻してください")
        workflows.restoring.add(workflow_id)
        try:
            changed = await worktrees.operation(turn_back)
        finally:
            workflows.restoring.discard(workflow_id)
    return changed.to_dict(include_steps=True)


@router.post("/{workflow_id}/subagent", status_code=201)
async def open_subagent(workflow_id: str, body: SubagentHandoffBody, request: Request):
    """Create an interactive subagent conversation pre-seeded with this workflow's context and working copy."""
    state = request.app.state
    snap = await run_in_threadpool(state.workflows.get, workflow_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    work_project = snap.state.get("work_project")
    target_project = (
        work_project if isinstance(work_project, str) and projects.exists(state.settings.omni_projects_dir, work_project)
        else snap.project
    )
    mode = "code" if body.role in ("implementer", "verifier") else "chat"
    role_title = {"implementer": "サブエージェント", "verifier": "独立検証", "reviewer": "レビュー"}[body.role]
    chosen = (
        body.target.model_dump() if body.target
        else (snap.config.get("evaluator") if body.role == "reviewer" else snap.config.get("verifier") if body.role == "verifier" else snap.config.get("coder"))
        or snap.config.get("coder")
    )
    last_step = next((s for s in reversed(snap.steps) if not body.node_id or s.node_id == body.node_id), None)
    goal = str(snap.config.get("goal") or snap.title)
    verify_cmd = snap.config.get("verify_command")
    context_lines = [
        f"# グラフ「{snap.title}」からの引き継ぎ（{role_title}）",
        f"- 対象フォルダ: `{target_project}`",
        f"- グラフ状態: {snap.status}（現在ノード: {snap.current_node or '完了'}）",
        f"- 元の目的:\n{goal}",
    ]
    if verify_cmd:
        context_lines.append(f"- 検証コマンド: `{verify_cmd}`")
    if last_step and last_step.summary:
        context_lines.append(f"- 直近ステップ（{last_step.node_id}）の要約:\n{last_step.summary[:3000]}")
    if body.role == "verifier":
        context_lines.append("独立した検証担当として、変更内容・テスト・エッジケースを確認し、問題があれば具体的な修正点を示してください。")
    elif body.role == "reviewer":
        context_lines.append("読み取り専用で差分・安全性・設計一貫性をレビューし、指摘と改善案を挙げてください。")
    if body.message.strip():
        context_lines.append(f"## ユーザーからの指示\n{body.message.strip()}")
    seeded = "\n\n".join(context_lines)

    def make_conv() -> str:
        now = now_ms()
        conv = Conversation(
            id=str(uuid.uuid4()),
            title=f"[{role_title}] {snap.title}"[:200],
            mode=mode,
            project=target_project,
            target=chosen,
            approval_mode=policy.clamp(snap.config.get("approval_mode"), state.settings) if mode == "code" else None,
            sort_key=float(now),
            created_at=now,
            updated_at=now,
        )
        with state.sessions.begin() as session:
            session.add(conv)
        return conv.id

    conv_id = await run_in_threadpool(make_conv)
    started = False
    if body.message.strip() and chosen and chosen.get("provider") and chosen.get("model"):
        await conversations._send_message(
            conv_id,
            conversations.Send(text=seeded, provider=chosen["provider"], model=chosen["model"], effort=chosen.get("effort")),
            request,
        )
        started = True
    return {"conversation_id": conv_id, "project": target_project, "prompt": seeded, "started": started}


@router.delete("/{workflow_id}")
async def delete_workflow(workflow_id: str, request: Request):
    """The run and its record; the files it changed and its copies stay."""
    try:
        await run_in_threadpool(request.app.state.workflows.delete, workflow_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="workflow_not_found")
    except RuntimeError:
        raise HTTPException(status_code=409, detail="実行中のグラフは、停止してから削除してください")
    return {"ok": True}

"""Multi-project Missions: coordinate shared contracts, parallel workflows, verification, and interactive subagents."""

from __future__ import annotations

import asyncio
import copy
import subprocess
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import app_settings, projects, scripts_runner
from ..agents import policy
from ..db import now_ms
from ..engine.harness import VERIFY_CONTRACTS_KEY, VerifyContract, run_verify, suggest_verify_contract
from ..models import Conversation, Message, Mission, MissionAgent, WorkflowRun
from . import conversations, inputs
from .workflows import ModelTargetBody

router = APIRouter(prefix="/api/missions")

Role = Literal["implementer", "verifier", "reviewer", "researcher"]
MissionStatus = Literal["active", "completed", "archived"]
ROLE_LABEL: dict[str, str] = {
    "implementer": "実装",
    "verifier": "検証",
    "reviewer": "レビュー",
    "researcher": "調査",
}


class MissionAgentSpec(BaseModel):
    project: str = Field(min_length=1, max_length=200)
    role: Role = "implementer"
    title: str = Field(default="", max_length=200)
    instruction: str = Field(default="", max_length=20_000)


class MissionConfigBody(BaseModel):
    kind: Literal["verify-fix", "plan-code-review", "research"] = "plan-code-review"
    coder: ModelTargetBody | None = None
    planner: ModelTargetBody | None = None
    evaluator: ModelTargetBody | None = None
    verifier: ModelTargetBody | None = None
    use_worktree: bool = False
    auto_commit: bool = False
    approval_mode: Literal["ask", "auto_edit", "auto"] | None = None
    auto_approve: list[Literal["plan_gate", "finish_gate"]] = Field(default_factory=list, max_length=2)


class CreateMissionBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1, max_length=50_000)
    contract: str = Field(default="", max_length=30_000)
    agents: list[MissionAgentSpec] = Field(min_length=1, max_length=24)
    config: MissionConfigBody = Field(default_factory=MissionConfigBody)


class UpdateMissionBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=50_000)
    contract: str | None = Field(default=None, max_length=30_000)
    status: MissionStatus | None = None
    config: MissionConfigBody | None = None


class UpdateAgentBody(BaseModel):
    role: Role | None = None
    title: str | None = Field(default=None, max_length=200)
    instruction: str | None = Field(default=None, max_length=20_000)


class SubagentChatBody(BaseModel):
    message: str = Field(default="", max_length=100_000)
    target: ModelTargetBody | None = None
    fresh: bool = False


class LaunchAgentBody(BaseModel):
    kind: Literal["verify-fix", "plan-code-review", "research"] | None = None
    coder: ModelTargetBody | None = None
    planner: ModelTargetBody | None = None
    evaluator: ModelTargetBody | None = None
    verifier: ModelTargetBody | None = None
    verify_command: str | None = Field(default=None, max_length=2000)
    use_worktree: bool | None = None
    auto_commit: bool | None = None


class VerifyAgentBody(BaseModel):
    command: str | None = Field(default=None, max_length=2000)
    timeout: int = Field(default=90, ge=5, le=300)
    spawn_reviewer: bool = False
    reviewer_target: ModelTargetBody | None = None
    note: str = Field(default="", max_length=4000)


class AddNoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    project: str | None = Field(default=None, max_length=200)
    author: str = Field(default="人間", max_length=80)
    broadcast: bool = False


def _short(project: str) -> str:
    return project.rstrip("/").split("/")[-1] or project


def _role_mode(role: str) -> Literal["chat", "code"]:
    return "code" if role in ("implementer", "verifier") else "chat"


def _build_prompt(mission: Mission, agent: MissionAgent, *, extra: str = "") -> str:
    parts = [
        f"# ミッション: {mission.title}",
        f"## 全体の目的\n{mission.goal.strip()}",
    ]
    if mission.contract.strip():
        parts.append(f"## 全プロジェクト共通の契約・ルール（厳守）\n{mission.contract.strip()}")
    if mission.shared_notes:
        notes = "\n".join(
            f"- [{item.get('project') or '全体'} / {item.get('author') or 'メモ'}] {item.get('text', '')}"
            for item in mission.shared_notes[-15:]
        )
        parts.append(f"## 共有メモ（他プロジェクトでの発見・決定）\n{notes}")
    role_guidance = {
        "implementer": "担当プロジェクトの範囲内で実装と検証を行ってください。対象外プロジェクトは変更しないでください。",
        "verifier": "担当プロジェクトの動作確認・テスト実行・境界条件の検証を行い、根拠付きで報告してください。明示的な依頼がない限り実装ファイルは変更しないでください。",
        "reviewer": "読み取り専用で差分・設計・セキュリティ・共通契約への準拠をレビューし、具体的な修正案を示してください。",
        "researcher": "読み取り専用で現状調査を行い、ファイルパスと根拠を簡潔にまとめてください。",
    }[agent.role]
    parts.append(
        f"## あなたの担当\n- プロジェクト: `{agent.project}`\n- 役割: {ROLE_LABEL.get(agent.role, agent.role)}（{agent.role}）\n- 方針: {role_guidance}"
    )
    if agent.instruction.strip():
        parts.append(f"## このプロジェクトでの個別指示\n{agent.instruction.strip()}")
    if extra.strip():
        parts.append(f"## 追加指示\n{extra.strip()}")
    return "\n\n".join(parts)


def _git_summary(root) -> str:
    try:
        status = subprocess.run(["git", "status", "--short"], cwd=root, capture_output=True, text=True, timeout=5)
        diff = subprocess.run(["git", "diff", "--stat"], cwd=root, capture_output=True, text=True, timeout=5)
        out = []
        if status.returncode == 0 and status.stdout.strip():
            out.append("### git status --short\n```text\n" + status.stdout.strip()[:2000] + "\n```")
        if diff.returncode == 0 and diff.stdout.strip():
            out.append("### git diff --stat\n```text\n" + diff.stdout.strip()[:2000] + "\n```")
        return "\n\n".join(out)
    except Exception:
        return ""


def _resolve_verify_contract(state: Any, session: Session, project: str, override: str | None, timeout: int) -> VerifyContract | None:
    cmd = (override or "").strip()
    if cmd:
        return VerifyContract(command=cmd, timeout=timeout)
    saved = app_settings.read(session, VERIFY_CONTRACTS_KEY, {})
    if isinstance(saved, dict) and isinstance(saved.get(project), dict) and saved[project].get("command"):
        entry = saved[project]
        return VerifyContract(command=str(entry["command"]), timeout=int(entry.get("timeout") or timeout))
    root = projects.project_path(state.settings.omni_projects_dir, project).resolve()
    suggested = suggest_verify_contract(root)
    if suggested is not None:
        return VerifyContract(command=suggested.command, timeout=timeout)
    return None


def _agent_is_busy(agent: MissionAgent, state: Any) -> bool:
    if agent.workflow_id and state.workflows.active(agent.workflow_id):
        return True
    if agent.conversation_id and state.runs.active_for(agent.conversation_id):
        return True
    if agent.verify_conversation_id and state.runs.active_for(agent.verify_conversation_id):
        return True
    return False


def _serialize_mission(mission: Mission, state: Any, session: Session) -> dict[str, Any]:
    wf_ids = [a.workflow_id for a in mission.agents if a.workflow_id]
    workflows = (
        {row.id: row for row in session.scalars(select(WorkflowRun).where(WorkflowRun.id.in_(wf_ids)))}
        if wf_ids else {}
    )
    conv_ids = [cid for a in mission.agents for cid in (a.conversation_id, a.verify_conversation_id) if cid]
    convs = (
        {row.id: row for row in session.scalars(select(Conversation).where(Conversation.id.in_(conv_ids)))}
        if conv_ids else {}
    )
    msg_counts = (
        dict(session.execute(
            select(Message.conversation_id, func.count(Message.id))
            .where(Message.conversation_id.in_(conv_ids))
            .group_by(Message.conversation_id)
        ).all())
        if conv_ids else {}
    )

    agents_out: list[dict[str, Any]] = []
    running_count = waiting_count = done_count = failed_count = verified_ok_count = 0
    total_cost = 0.0

    for agent in mission.agents:
        wf = workflows.get(agent.workflow_id) if agent.workflow_id else None
        conv = convs.get(agent.conversation_id) if agent.conversation_id else None
        vconv = convs.get(agent.verify_conversation_id) if agent.verify_conversation_id else None
        active_chat = state.runs.active_for(conv.id) if conv else None
        active_verify = state.runs.active_for(vconv.id) if vconv else None
        wf_pending = sum(1 for item in state.workflows.pending.values() if wf and item.workflow_id == wf.id)
        chat_pending = len(active_chat.pending) if active_chat else 0
        verify_pending = len(active_verify.pending) if active_verify else 0
        pending_approvals = wf_pending + chat_pending + verify_pending + (1 if wf and wf.status == "waiting_approval" else 0)

        if wf and isinstance(wf.usage, dict) and wf.usage.get("costUsd"):
            total_cost += float(wf.usage["costUsd"])

        if pending_approvals > 0:
            live_status = "waiting_approval"
            waiting_count += 1
        elif (wf and (wf.status in ("running", "pending") or state.workflows.active(wf.id))) or active_chat or active_verify:
            live_status = "running"
            running_count += 1
        elif wf and wf.status == "failed":
            live_status = "failed"
            failed_count += 1
        elif wf and wf.status == "complete":
            live_status = "complete"
            done_count += 1
        elif wf and wf.status in ("paused", "interrupted"):
            live_status = wf.status
        elif wf and wf.status == "cancelled":
            live_status = "cancelled"
        elif conv and msg_counts.get(conv.id, 0) > 0:
            live_status = "active_chat"
        else:
            live_status = "idle"

        if isinstance(agent.last_verify, dict) and agent.last_verify.get("ok") is True:
            verified_ok_count += 1

        agents_out.append({
            "id": agent.id,
            "mission_id": agent.mission_id,
            "project": agent.project,
            "role": agent.role,
            "title": agent.title or f"{_short(agent.project)} · {ROLE_LABEL.get(agent.role, agent.role)}",
            "instruction": agent.instruction,
            "workflow_id": wf.id if wf else None,
            "workflow_status": wf.status if wf else None,
            "workflow_node": wf.current_node if wf else None,
            "workflow_error": (wf.error or {}).get("message") if wf and wf.error else None,
            "conversation_id": conv.id if conv else None,
            "conversation_messages": msg_counts.get(conv.id, 0) if conv else 0,
            "active_run": active_chat.id if active_chat else None,
            "verify_conversation_id": vconv.id if vconv else None,
            "verify_active_run": active_verify.id if active_verify else None,
            "pending_approvals": pending_approvals,
            "last_verify": copy.deepcopy(agent.last_verify),
            "live_status": live_status,
            "created_at": agent.created_at,
            "updated_at": agent.updated_at,
        })

    return {
        "id": mission.id,
        "title": mission.title,
        "goal": mission.goal,
        "contract": mission.contract,
        "shared_notes": copy.deepcopy(mission.shared_notes or []),
        "status": mission.status,
        "config": copy.deepcopy(mission.config or {}),
        "agents": agents_out,
        "summary": {
            "total": len(agents_out),
            "running": running_count,
            "waiting": waiting_count,
            "done": done_count,
            "failed": failed_count,
            "verified_ok": verified_ok_count,
            "cost_usd": round(total_cost, 6),
        },
        "created_at": mission.created_at,
        "updated_at": mission.updated_at,
    }


def _load_mission(session: Session, mission_id: str) -> Mission:
    mission = session.get(Mission, mission_id)
    if mission is None:
        raise HTTPException(status_code=404, detail="mission_not_found")
    return mission


def _load_agent(session: Session, mission_id: str, agent_id: str) -> tuple[Mission, MissionAgent]:
    mission = _load_mission(session, mission_id)
    agent = session.get(MissionAgent, agent_id)
    if agent is None or agent.mission_id != mission.id:
        raise HTTPException(status_code=404, detail="mission_agent_not_found")
    return mission, agent


@router.get("")
async def list_missions(request: Request, limit: int = 30):
    state = request.app.state
    bounded = max(1, min(limit, 100))

    def read():
        with state.sessions() as session:
            rows = list(session.scalars(select(Mission).order_by(Mission.updated_at.desc()).limit(bounded)))
            return [_serialize_mission(row, state, session) for row in rows]

    return {"missions": await run_in_threadpool(read)}


@router.post("", status_code=201)
async def create_mission(body: CreateMissionBody, request: Request):
    state = request.app.state
    for spec in body.agents:
        if not projects.exists(state.settings.omni_projects_dir, spec.project):
            raise HTTPException(status_code=400, detail=f"プロジェクトが見つかりません: {spec.project}")
    now = now_ms()
    cfg = body.config.model_dump()
    if cfg.get("approval_mode"):
        cfg["approval_mode"] = policy.clamp(cfg["approval_mode"], state.settings)

    def write():
        mission = Mission(
            id=str(uuid.uuid4()),
            title=body.title.strip(),
            goal=body.goal.strip(),
            contract=body.contract.strip(),
            shared_notes=[],
            status="active",
            config=cfg,
            created_at=now,
            updated_at=now,
        )
        with state.sessions.begin() as session:
            session.add(mission)
            for idx, spec in enumerate(body.agents):
                session.add(MissionAgent(
                    id=str(uuid.uuid4()),
                    mission_id=mission.id,
                    project=spec.project,
                    role=spec.role,
                    title=spec.title.strip() or f"{_short(spec.project)} · {ROLE_LABEL.get(spec.role, spec.role)}",
                    instruction=spec.instruction.strip(),
                    created_at=now + idx,
                    updated_at=now + idx,
                ))
        with state.sessions() as session:
            return _serialize_mission(_load_mission(session, mission.id), state, session)

    return await run_in_threadpool(write)


@router.get("/{mission_id}")
async def get_mission(mission_id: str, request: Request):
    state = request.app.state

    def read():
        with state.sessions() as session:
            return _serialize_mission(_load_mission(session, mission_id), state, session)

    return await run_in_threadpool(read)


@router.patch("/{mission_id}")
async def update_mission(mission_id: str, body: UpdateMissionBody, request: Request):
    state = request.app.state

    def write():
        with state.sessions.begin() as session:
            mission = _load_mission(session, mission_id)
            if body.title is not None:
                mission.title = body.title.strip()
            if body.goal is not None:
                mission.goal = body.goal.strip()
            if body.contract is not None:
                mission.contract = body.contract.strip()
            if body.status is not None:
                mission.status = body.status
            if body.config is not None:
                cfg = body.config.model_dump()
                if cfg.get("approval_mode"):
                    cfg["approval_mode"] = policy.clamp(cfg["approval_mode"], state.settings)
                mission.config = cfg
            mission.updated_at = now_ms()
        with state.sessions() as session:
            return _serialize_mission(_load_mission(session, mission_id), state, session)

    return await run_in_threadpool(write)


@router.delete("/{mission_id}")
async def delete_mission(mission_id: str, request: Request):
    state = request.app.state

    def remove():
        with state.sessions.begin() as session:
            mission = _load_mission(session, mission_id)
            if any(_agent_is_busy(agent, state) for agent in mission.agents):
                raise HTTPException(status_code=409, detail="実行中のサブエージェントがあります。先に停止してください")
            session.delete(mission)

    await run_in_threadpool(remove)
    return {"ok": True}


@router.post("/{mission_id}/agents", status_code=201)
async def add_agent(mission_id: str, body: MissionAgentSpec, request: Request):
    state = request.app.state
    if not projects.exists(state.settings.omni_projects_dir, body.project):
        raise HTTPException(status_code=400, detail=f"プロジェクトが見つかりません: {body.project}")

    def write():
        now = now_ms()
        with state.sessions.begin() as session:
            mission = _load_mission(session, mission_id)
            session.add(MissionAgent(
                id=str(uuid.uuid4()),
                mission_id=mission.id,
                project=body.project,
                role=body.role,
                title=body.title.strip() or f"{_short(body.project)} · {ROLE_LABEL.get(body.role, body.role)}",
                instruction=body.instruction.strip(),
                created_at=now,
                updated_at=now,
            ))
            mission.updated_at = now
        with state.sessions() as session:
            return _serialize_mission(_load_mission(session, mission_id), state, session)

    return await run_in_threadpool(write)


@router.patch("/{mission_id}/agents/{agent_id}")
async def update_agent(mission_id: str, agent_id: str, body: UpdateAgentBody, request: Request):
    state = request.app.state

    def write():
        now = now_ms()
        with state.sessions.begin() as session:
            mission, agent = _load_agent(session, mission_id, agent_id)
            if body.role is not None:
                agent.role = body.role
            if body.title is not None:
                agent.title = body.title.strip() or f"{_short(agent.project)} · {ROLE_LABEL.get(agent.role, agent.role)}"
            if body.instruction is not None:
                agent.instruction = body.instruction.strip()
            agent.updated_at = now
            mission.updated_at = now
        with state.sessions() as session:
            return _serialize_mission(_load_mission(session, mission_id), state, session)

    return await run_in_threadpool(write)


@router.delete("/{mission_id}/agents/{agent_id}")
async def delete_agent(mission_id: str, agent_id: str, request: Request):
    state = request.app.state

    def remove():
        with state.sessions.begin() as session:
            mission, agent = _load_agent(session, mission_id, agent_id)
            if _agent_is_busy(agent, state):
                raise HTTPException(status_code=409, detail="実行中のサブエージェントは削除できません")
            session.delete(agent)
            mission.updated_at = now_ms()
        with state.sessions() as session:
            return _serialize_mission(_load_mission(session, mission_id), state, session)

    return await run_in_threadpool(remove)


def _ensure_conversation(
    session: Session,
    state: Any,
    mission: Mission,
    agent: MissionAgent,
    *,
    verify: bool = False,
    fresh: bool = False,
    target: dict[str, Any] | None = None,
) -> tuple[Conversation, bool]:
    existing_id = agent.verify_conversation_id if verify else agent.conversation_id
    if existing_id and not fresh:
        conv = session.get(Conversation, existing_id)
        if conv is not None:
            return conv, False
    now = now_ms()
    mode = "chat" if verify else _role_mode(agent.role)
    prefix = "検証" if verify else ROLE_LABEL.get(agent.role, agent.role)
    title = f"[{prefix}] {_short(agent.project)} · {mission.title}"[:200]
    approval = policy.clamp((mission.config or {}).get("approval_mode"), state.settings)
    conv = Conversation(
        id=str(uuid.uuid4()),
        title=title,
        mode=mode,
        project=agent.project,
        target=copy.deepcopy(target) if target else None,
        approval_mode=approval if mode == "code" else None,
        sort_key=float(now),
        created_at=now,
        updated_at=now,
    )
    session.add(conv)
    if verify:
        agent.verify_conversation_id = conv.id
    else:
        agent.conversation_id = conv.id
    agent.updated_at = now
    mission.updated_at = now
    return conv, True


@router.post("/{mission_id}/agents/{agent_id}/chat")
async def subagent_chat(mission_id: str, agent_id: str, body: SubagentChatBody, request: Request):
    """Open or instruct an interactive subagent conversation (starts a turn or steers an active run)."""
    state = request.app.state
    text = body.message.strip()

    def prepare():
        with state.sessions.begin() as session:
            mission, agent = _load_agent(session, mission_id, agent_id)
            cfg = mission.config or {}
            default_target = cfg.get("coder") if _role_mode(agent.role) == "code" else (cfg.get("evaluator") or cfg.get("coder"))
            chosen_target = body.target.model_dump() if body.target else default_target
            conv, created = _ensure_conversation(session, state, mission, agent, verify=False, fresh=body.fresh, target=chosen_target)
            msg_count = session.scalar(select(func.count(Message.id)).where(Message.conversation_id == conv.id)) or 0
            seeded = _build_prompt(mission, agent, extra=text) if msg_count == 0 else text
            return conv.id, conv.target or chosen_target, msg_count == 0, seeded

    conv_id, target, is_first, prompt_to_send = await run_in_threadpool(prepare)
    delivery = "opened"
    active = state.runs.active_for(conv_id)

    if text:
        if active is not None:
            result = await inputs.submit(active.id, inputs.Input(id=uuid.uuid4(), text=text), request)
            delivery = str(result.get("status") or "queued")
        else:
            if not target or not target.get("provider") or not target.get("model"):
                raise HTTPException(status_code=400, detail="使用するモデルを設定してください")
            send_body = conversations.Send(
                text=prompt_to_send if is_first else text,
                provider=target["provider"],
                model=target["model"],
                effort=target.get("effort"),
            )
            await conversations._send_message(conv_id, send_body, request)
            delivery = "started"
            active = state.runs.active_for(conv_id)

    def read_back():
        with state.sessions() as session:
            data = _serialize_mission(_load_mission(session, mission_id), state, session)
            agent_data = next(item for item in data["agents"] if item["id"] == agent_id)
            return {"mission": data, "agent": agent_data, "conversation_id": conv_id,
                    "active_run": active.id if active else None, "delivery": delivery}

    return await run_in_threadpool(read_back)


def _start_agent_workflow(state: Any, mission: Mission, agent: MissionAgent, overrides: LaunchAgentBody | None = None) -> dict[str, Any]:
    cfg = copy.deepcopy(mission.config or {})
    kind = (overrides.kind if overrides and overrides.kind else None) or cfg.get("kind") or "plan-code-review"
    if agent.role == "researcher":
        kind = "research"
    coder = (overrides.coder.model_dump() if overrides and overrides.coder else None) or cfg.get("coder")
    if not coder:
        raise ValueError("ミッションの実装モデル（coder）が未設定です")
    planner = (overrides.planner.model_dump() if overrides and overrides.planner else None) or cfg.get("planner")
    evaluator = (overrides.evaluator.model_dump() if overrides and overrides.evaluator else None) or cfg.get("evaluator")
    verifier = (overrides.verifier.model_dump() if overrides and overrides.verifier else None) or cfg.get("verifier")
    use_worktree = overrides.use_worktree if overrides and overrides.use_worktree is not None else bool(cfg.get("use_worktree"))
    auto_commit = overrides.auto_commit if overrides and overrides.auto_commit is not None else bool(cfg.get("auto_commit"))

    with state.sessions() as session:
        contract = _resolve_verify_contract(state, session, agent.project, overrides.verify_command if overrides else None, 90)
    verify_command = None if kind == "research" else (contract.command if contract else None)
    wf_config: dict[str, Any] = {
        "goal": _build_prompt(mission, agent),
        "tasks": [],
        "coder": coder,
        "planner": planner,
        "evaluator": evaluator if kind == "plan-code-review" else None,
        "verifier": verifier if kind == "plan-code-review" else None,
        "verify_command": verify_command,
        "verify_timeout": contract.timeout if contract else 90,
        "max_attempts": 3,
        "max_review_rounds": 2,
        "rubric_path": None,
        "review_parts": False,
        "max_parallel": 2,
        "use_worktree": use_worktree and kind != "research",
        "auto_commit": auto_commit and kind != "research",
        "approval_mode": policy.clamp(cfg.get("approval_mode"), state.settings),
        "auto_approve": list(cfg.get("auto_approve") or []),
        "allow_rules": [],
    }
    snap = state.workflows.create_and_start(
        kind=kind,
        title=f"{mission.title}: {_short(agent.project)}"[:200],
        project=agent.project,
        config=wf_config,
        conversation_id=agent.conversation_id,
    )
    with state.sessions.begin() as session:
        row = session.get(MissionAgent, agent.id)
        if row is not None:
            row.workflow_id = snap.id
            row.updated_at = now_ms()
        mrow = session.get(Mission, mission.id)
        if mrow is not None:
            mrow.updated_at = now_ms()
    return snap.to_dict(include_steps=True)


@router.post("/{mission_id}/agents/{agent_id}/launch", status_code=202)
async def launch_agent(mission_id: str, agent_id: str, body: LaunchAgentBody, request: Request):
    state = request.app.state

    def load():
        with state.sessions() as session:
            mission, agent = _load_agent(session, mission_id, agent_id)
            if _agent_is_busy(agent, state):
                raise HTTPException(status_code=409, detail="このサブエージェントはすでに実行中です")
            return copy.deepcopy(mission), copy.deepcopy(agent)

    mission, agent = await run_in_threadpool(load)
    try:
        workflow = _start_agent_workflow(state, mission, agent, body)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    def read_back():
        with state.sessions() as session:
            return {"mission": _serialize_mission(_load_mission(session, mission_id), state, session), "workflow": workflow}

    return await run_in_threadpool(read_back)


@router.post("/{mission_id}/launch-all", status_code=202)
async def launch_all(mission_id: str, request: Request):
    state = request.app.state

    def load():
        with state.sessions() as session:
            mission = _load_mission(session, mission_id)
            return copy.deepcopy(mission), [copy.deepcopy(a) for a in mission.agents]

    mission, agents = await run_in_threadpool(load)
    started, skipped, errors = [], [], []
    for agent in agents:
        if _agent_is_busy(agent, state):
            skipped.append({"agent_id": agent.id, "project": agent.project, "reason": "実行中"})
            continue
        try:
            wf = _start_agent_workflow(state, mission, agent)
            started.append({"agent_id": agent.id, "project": agent.project, "workflow_id": wf["id"]})
        except ValueError as exc:
            errors.append({"agent_id": agent.id, "project": agent.project, "error": str(exc)})

    def read_back():
        with state.sessions() as session:
            return {"mission": _serialize_mission(_load_mission(session, mission_id), state, session),
                    "started": started, "skipped": skipped, "errors": errors}

    return await run_in_threadpool(read_back)


async def _run_agent_verify(state: Any, mission_id: str, agent_id: str, command: str | None, timeout: int) -> dict[str, Any]:
    if not state.settings.omni_allow_terminal:
        raise HTTPException(status_code=403, detail="コマンドの実行が許可されていません（OMNI_ALLOW_TERMINAL が必要です）")

    def resolve():
        with state.sessions() as session:
            _mission, agent = _load_agent(session, mission_id, agent_id)
            contract = _resolve_verify_contract(state, session, agent.project, command, timeout)
            return agent.project, contract

    project, contract = await run_in_threadpool(resolve)
    if contract is None:
        record = {
            "ok": False, "command": None, "exit_code": None, "timed_out": False,
            "error_excerpt": "検証コマンドが見つかりません（scripts/check や verify-contract を設定してください）",
            "checked_at": now_ms(),
        }
    else:
        try:
            res = await run_verify(state.settings, project, contract)
        except scripts_runner.ScriptError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        record = {
            "ok": res.ok, "command": contract.command, "exit_code": res.exit_code,
            "timed_out": res.timed_out, "duration": round(res.duration, 2),
            "error_excerpt": (res.error_excerpt or res.output or "")[-4000:],
            "checked_at": now_ms(),
        }

    def save_record():
        with state.sessions.begin() as session:
            mission, agent = _load_agent(session, mission_id, agent_id)
            agent.last_verify = record
            agent.updated_at = now_ms()
            mission.updated_at = now_ms()

    await run_in_threadpool(save_record)
    return record


@router.post("/{mission_id}/agents/{agent_id}/verify")
async def verify_agent(mission_id: str, agent_id: str, body: VerifyAgentBody, request: Request):
    """Run the project's verify command and optionally open/run an independent verifier/reviewer subagent."""
    state = request.app.state
    record = await _run_agent_verify(state, mission_id, agent_id, body.command, body.timeout)
    verify_conv_id: str | None = None
    review_started = False

    if body.spawn_reviewer:
        def prepare_reviewer():
            with state.sessions.begin() as session:
                mission, agent = _load_agent(session, mission_id, agent_id)
                cfg = mission.config or {}
                chosen = (body.reviewer_target.model_dump() if body.reviewer_target else None) or cfg.get("evaluator") or cfg.get("coder")
                conv, _created = _ensure_conversation(session, state, mission, agent, verify=True, target=chosen)
                root = projects.project_path(state.settings.omni_projects_dir, agent.project).resolve()
                git_text = _git_summary(root)
                status_text = "合格" if record.get("ok") else f"失敗（終了コード {record.get('exit_code')}）"
                prompt = (
                    f"{_build_prompt(mission, agent)}\n\n"
                    f"## 独立検証の依頼\n"
                    f"- 検証コマンド: `{record.get('command') or '未設定'}`\n"
                    f"- 結果: {status_text}\n"
                    + (f"```text\n{record.get('error_excerpt')}\n```\n" if record.get("error_excerpt") else "")
                    + (f"\n{git_text}\n" if git_text else "")
                    + (f"\n### 確認したい観点\n{body.note.strip()}\n" if body.note.strip() else "")
                    + "\n共通契約・バグ・セキュリティ・テスト漏れを独立した視点で検証し、問題があれば具体的な修正指示を箇条書きで示してください。"
                )
                return conv.id, conv.target or chosen, prompt

        verify_conv_id, target, prompt = await run_in_threadpool(prepare_reviewer)
        if target and target.get("provider") and target.get("model") and not state.runs.active_for(verify_conv_id):
            await conversations._send_message(
                verify_conv_id,
                conversations.Send(text=prompt, provider=target["provider"], model=target["model"], effort=target.get("effort")),
                request,
            )
            review_started = True

    def read_back():
        with state.sessions() as session:
            return {
                "mission": _serialize_mission(_load_mission(session, mission_id), state, session),
                "verify": record,
                "verify_conversation_id": verify_conv_id,
                "review_started": review_started,
            }

    return await run_in_threadpool(read_back)


@router.post("/{mission_id}/verify-all")
async def verify_all(mission_id: str, request: Request):
    state = request.app.state
    if not state.settings.omni_allow_terminal:
        raise HTTPException(status_code=403, detail="コマンドの実行が許可されていません（OMNI_ALLOW_TERMINAL が必要です）")

    def agent_ids():
        with state.sessions() as session:
            mission = _load_mission(session, mission_id)
            return [(a.id, a.project) for a in mission.agents]

    targets = await run_in_threadpool(agent_ids)
    results = await asyncio.gather(*(_run_agent_verify(state, mission_id, aid, None, 90) for aid, _ in targets))
    summary = [{"agent_id": aid, "project": proj, **rec} for (aid, proj), rec in zip(targets, results)]

    def read_back():
        with state.sessions() as session:
            return {"mission": _serialize_mission(_load_mission(session, mission_id), state, session), "results": summary}

    return await run_in_threadpool(read_back)


@router.post("/{mission_id}/notes", status_code=201)
async def add_note(mission_id: str, body: AddNoteBody, request: Request):
    """Promote a finding/rule to the Mission's shared notes and optionally broadcast it to active subagents."""
    state = request.app.state
    note = {
        "id": str(uuid.uuid4()),
        "author": body.author.strip() or "人間",
        "project": body.project,
        "text": body.text.strip(),
        "created_at": now_ms(),
    }

    def save_note():
        with state.sessions.begin() as session:
            mission = _load_mission(session, mission_id)
            notes = list(mission.shared_notes or [])
            if len(notes) >= 100:
                raise HTTPException(status_code=409, detail="共有メモは100件までです")
            notes.append(note)
            mission.shared_notes = notes
            mission.updated_at = now_ms()
            return [a.conversation_id for a in mission.agents if a.conversation_id]

    conv_ids = await run_in_threadpool(save_note)
    broadcasted: list[dict[str, Any]] = []
    if body.broadcast:
        wire = f"[ミッション共有メモ / {note['project'] or '全体'}] {note['text']}"
        for cid in conv_ids:
            run = state.runs.active_for(cid)
            if run is None:
                continue
            try:
                res = await inputs.submit(run.id, inputs.Input(id=uuid.uuid4(), text=wire), request)
                broadcasted.append({"conversation_id": cid, "status": res.get("status")})
            except HTTPException:
                continue

    def read_back():
        with state.sessions() as session:
            return {"mission": _serialize_mission(_load_mission(session, mission_id), state, session),
                    "note": note, "broadcasted": broadcasted}

    return await run_in_threadpool(read_back)


@router.post("/{mission_id}/cancel-all")
async def cancel_all(mission_id: str, request: Request):
    """Kill switch: stop every active workflow and subagent conversation run in this mission."""
    state = request.app.state

    def targets():
        with state.sessions() as session:
            mission = _load_mission(session, mission_id)
            return [(a.workflow_id, a.conversation_id, a.verify_conversation_id) for a in mission.agents]

    items = await run_in_threadpool(targets)
    cancelled_workflows = 0
    cancelled_runs = 0
    for wf_id, cid, vcid in items:
        if wf_id and state.workflows.cancel(wf_id):
            cancelled_workflows += 1
        for conv_id in (cid, vcid):
            if not conv_id:
                continue
            run = state.runs.active_for(conv_id)
            if run and state.runs.cancel(run.id):
                cancelled_runs += 1

    def read_back():
        with state.sessions() as session:
            return {
                "mission": _serialize_mission(_load_mission(session, mission_id), state, session),
                "cancelled_workflows": cancelled_workflows,
                "cancelled_runs": cancelled_runs,
            }

    return await run_in_threadpool(read_back)

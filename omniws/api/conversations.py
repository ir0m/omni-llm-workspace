"""Conversations: list, create, rename, pin, hide, reorder, fork, delete, and send a message."""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import blocks, context as context_state
from .. import mcp_tools, native_actions, projects, routing, shared_log
from ..auth import load_secret
from ..agents import policy
from ..agents.base import Agent, Turn
from ..agents.handover import build_prompt, turn_items
from ..agents.opencode import FREE, PROVIDER_IDS, OpenCodeAgent
from ..db import now_ms
from ..engine.harness import BudgetTracker, RunBudget, add_usage
from ..engine.router import FALLBACK_CODES, MAX_FALLBACKS
from ..events import route_update
from .. import attachments as files
from ..history import as_parts, chat_history
from ..models import AgentSession, Conversation, ExternalSession, Message
from ..external_sessions import origin, remember_deleted, same_origin
from ..providers.base import ChatProvider, ChatRequest, ProviderError
from ..runs import Run, RunManager

log = logging.getLogger(__name__)
TITLE_LENGTH = 40
# Agents that take both Chat and Code turns themselves (OpenCode only runs Code turns for providers)
DIRECT_AGENTS = ("codex", "claude_code", "claude_code_api")
router = APIRouter(prefix="/api/conversations")


def chat_web_search(provider: Any, settings: Any) -> bool:
    """Chat offers the provider's own server-side web tools when it has them and the server allows it."""
    return bool(settings.omni_chat_web_search and getattr(provider, "web_search", False))


def replay_format(provider: Any, settings: Any) -> str | None:
    """Native replay data is only valid with the same tool set, so web tools are part of its format."""
    base = getattr(provider, "context_format", None)
    return f"{base}+web" if base and chat_web_search(provider, settings) else base


def db(request: Request):
    yield from request.app.state.get_session()


def mcp_servers_for(state, off: list[str]) -> list[dict[str, Any]]:
    """The MCP servers a Chat turn uses: enabled in settings, allowed by .env, not turned off here."""
    from ..app_settings import read
    if not state.settings.omni_allow_mcp:
        return []
    with state.sessions() as session:
        servers = read(session, mcp_tools.KEY, [])
    return [server for server in servers if server.get("enabled", True) and server["id"] not in off
            and mcp_tools.usable(server, state.settings)]


def conversation_dict(conversation: Conversation, runs: RunManager) -> dict[str, Any]:
    active = runs.active_for(conversation.id)
    return {"id": conversation.id, "title": conversation.title, "mode": conversation.mode,
            "has_native_session": any(item.agent in DIRECT_AGENTS and not item.ephemeral for item in conversation.agent_sessions),
            "project": conversation.project, "temporary": conversation.temporary, "pinned": conversation.pinned,
            "hidden": conversation.hidden, "forked_from": conversation.forked_from, "target": conversation.target,
            "approval_mode": conversation.approval_mode, "allow_rules": conversation.allow_rules or [],
            "plan_mode": bool(conversation.plan_mode),
            "mcp_off": conversation.mcp_off or [],
            "created_at": conversation.created_at, "updated_at": conversation.updated_at,
            "active_run": active.id if active else None}


def message_dict(message: Message) -> dict[str, Any]:
    return {"id": message.id, "seq": message.seq, "role": message.role, "content": message.content,
            "provider": message.provider, "model": message.model, "agent": message.agent, "mode": message.mode,
            "status": message.status, "error": message.error, "usage": message.usage,
            "created_at": message.created_at}


def check_project(request: Request, name: str | None) -> str | None:
    if not name:
        return None
    if not projects.exists(request.app.state.settings.omni_projects_dir, name):
        raise HTTPException(status_code=400, detail="project_not_found")
    return name


def find(session: Session, conversation_id: str) -> Conversation:
    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="conversation_not_found")
    return conversation


class NewConversation(BaseModel):
    title: str = Field(default="", max_length=200)
    temporary: bool = False
    mode: Literal["chat", "code"] = "chat"
    project: str | None = Field(default=None, max_length=200)
    approval_mode: Literal["ask", "auto_edit", "auto"] | None = None
    plan_mode: bool = False
    mcp_off: list[Annotated[str, Field(max_length=20)]] = Field(default_factory=list, max_length=100)


class ConversationPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    pinned: bool | None = None
    hidden: bool | None = None
    temporary: bool | None = None
    mode: Literal["chat", "code"] | None = None
    # A project name, or "" to take the conversation out of its project
    project: str | None = Field(default=None, max_length=200)
    approval_mode: Literal["ask", "auto_edit", "auto"] | None = None
    plan_mode: bool | None = None
    clear_allow_rules: bool = False
    mcp_off: list[Annotated[str, Field(max_length=20)]] | None = Field(default=None, max_length=100)


class Order(BaseModel):
    ids: list[str] = Field(max_length=1000)


class Fork(BaseModel):
    # Copy the conversation up to and including this message (all of it when omitted)
    message_id: str | None = None


class Send(BaseModel):
    text: str = Field(default="", max_length=200_000)
    # Uploaded with POST /api/attachments
    attachments: list[Annotated[str, Field(max_length=32)]] = Field(default_factory=list, max_length=files.MAX_PER_MESSAGE)
    provider: str
    model: str = Field(min_length=1, max_length=200)
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    system: str | None = Field(default=None, max_length=20_000)


@router.get("")
def list_conversations(request: Request, include_hidden: bool = False, session: Session = Depends(db)):
    query = select(Conversation).order_by(Conversation.pinned.desc(), Conversation.sort_key.desc())
    if not include_hidden:
        query = query.where(Conversation.hidden.is_(False))
    runs: RunManager = request.app.state.runs
    return [conversation_dict(conversation, runs) for conversation in session.scalars(query)]


@router.post("", status_code=201)
def create_conversation(body: NewConversation, request: Request, session: Session = Depends(db)):
    now = now_ms()
    project = check_project(request, body.project)
    approval = policy.clamp(body.approval_mode, request.app.state.settings) if body.approval_mode else None
    conversation = Conversation(id=str(uuid.uuid4()), title=body.title.strip(), temporary=body.temporary,
                                mode=body.mode, project=project, approval_mode=approval, plan_mode=body.plan_mode,
                                sort_key=float(now),
                                mcp_off=list(dict.fromkeys(body.mcp_off)),
                                created_at=now, updated_at=now)
    session.add(conversation)
    session.commit()
    return conversation_dict(conversation, request.app.state.runs)


@router.put("/order")
def reorder(body: Order, session: Session = Depends(db)):
    """Puts the given conversations in this order, first on top; others keep their place."""
    conversations = {item.id: item for item in session.scalars(select(Conversation).where(Conversation.id.in_(body.ids)))}
    top = max(float(now_ms()), session.scalar(select(func.max(Conversation.sort_key))) or 0.0)
    for position, conversation_id in enumerate(body.ids):
        if conversation_id in conversations:
            conversations[conversation_id].sort_key = top - position
    session.commit()
    return {"ok": True}


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: str, request: Request):
    state = request.app.state
    async with state.external_sessions.lock:
        error = await state.external_sessions.sync(conversation_id)
        def read():
            with state.sessions() as session:
                conversation = find(session, conversation_id)
                return {**conversation_dict(conversation, state.runs), "sync_error": error,
                        "messages": [message_dict(message) for message in conversation.messages],
                        "context": conversation.context if context_state.valid(conversation.context, conversation.messages) else None,
                        "pending_inputs": conversation.pending_inputs or []}
        return await run_in_threadpool(read)


@router.patch("/{conversation_id}")
async def update_conversation(conversation_id: str, body: ConversationPatch, request: Request,
                              session: Session = Depends(db)):
    async with request.app.state.external_sessions.lock:
        conversation = find(session, conversation_id)
        if body.title is not None:
            if request.app.state.runs.active_for(conversation_id):
                raise HTTPException(409, "reply_in_progress")
            try:
                await native_actions.rename(request.app.state, session, conversation, body.title.strip())
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(502, "CLI側の改名に失敗しました。一部だけ変更された可能性があります。更新して確認してください")
        return _update_conversation(conversation_id, body, request, session)


def _update_conversation(conversation_id: str, body: ConversationPatch, request: Request,
                        session: Session = Depends(db)):
    conversation = find(session, conversation_id)
    changes = body.model_dump(exclude_none=True)
    if changes.pop("clear_allow_rules", False):
        conversation.allow_rules = []
    if "approval_mode" in changes:  # never looser than OMNI_APPROVAL_MAX
        conversation.approval_mode = policy.clamp(changes.pop("approval_mode"), request.app.state.settings)
    if "project" in changes:
        conversation.project = check_project(request, changes.pop("project"))
        if conversation.project is None:
            conversation.mode = "chat"
    for name, value in changes.items():
        setattr(conversation, name, value.strip() if isinstance(value, str) else value)
    conversation.updated_at = now_ms()
    session.commit()
    return conversation_dict(conversation, request.app.state.runs)


@router.delete("/{conversation_id}")
async def delete_conversation(conversation_id: str, request: Request, native: bool = False, session: Session = Depends(db)):
    async with request.app.state.external_sessions.lock:
        conversation = find(session, conversation_id)
        if native:
            if request.app.state.runs.active_for(conversation_id):
                raise HTTPException(409, "reply_in_progress")
            try:
                await native_actions.delete(request.app.state, session, conversation)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(502, "CLI側の削除に失敗しました。アプリの会話は残しています。CLI側の状態を確認してください")
        return _delete_conversation(conversation_id, request, session)


def _delete_conversation(conversation_id: str, request: Request, session: Session = Depends(db)):
    conversation = find(session, conversation_id)
    runs: RunManager = request.app.state.runs
    active = runs.active_for(conversation_id)
    if active:
        runs.cancel(active.id)
    remember_deleted(session, conversation, request.app.state.settings.omni_projects_dir)
    session.delete(conversation)
    session.commit()
    collect_attachments(request.app.state)
    return {"ok": True}


def collect_attachments(state) -> None:
    from .attachments import collect
    try:
        collect(state)
    except Exception:
        log.exception("cleaning up attachments failed")


@router.post("/{conversation_id}/fork", status_code=201)
async def fork_conversation(conversation_id: str, body: Fork, request: Request, session: Session = Depends(db)):
    async with request.app.state.external_sessions.lock:
        if request.app.state.runs.active_for(conversation_id):
            raise HTTPException(409, "reply_in_progress")
        error = await request.app.state.external_sessions.sync(conversation_id)
        if error:
            raise HTTPException(409, error)
        return await _fork_conversation(conversation_id, body, request, session)


async def _fork_conversation(conversation_id: str, body: Fork, request: Request, session: Session = Depends(db)):
    source = find(session, conversation_id)
    messages = [message for message in source.messages if message.status != "streaming"]
    if body.message_id:
        cut = next((message.seq for message in messages if message.id == body.message_id), None)
        if cut is None:
            raise HTTPException(status_code=404, detail="message_not_found")
        messages = [message for message in messages if message.seq <= cut]
    now = now_ms()
    copy = Conversation(id=str(uuid.uuid4()), title=f"{source.title or '無題'}（分岐）"[:200], mode=source.mode,
                        project=source.project, temporary=source.temporary, forked_from=source.id,
                        target=source.target, approval_mode=source.approval_mode, sort_key=float(now), created_at=now, updated_at=now)
    session.add(copy)
    copies = {message.id: str(uuid.uuid4()) for message in messages}
    for message in messages:
        session.add(Message(id=copies[message.id], conversation_id=copy.id, seq=message.seq, role=message.role,
                            content=message.content, provider=message.provider, model=message.model,
                            agent=message.agent, mode=message.mode, status=message.status, error=message.error,
                            usage=message.usage, created_at=message.created_at))
    made = []
    try:
        made = await native_actions.fork(request.app.state, session, source, copy, messages, copies)
        session.commit()
    except Exception as exc:
        session.rollback()
        await native_actions.discard(made)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(502, "CLI側の分岐に失敗しました。元の会話は変更していません") from exc
    return conversation_dict(copy, request.app.state.runs)


def check_attachments(items: list[dict[str, Any]], mode: str, provider: ChatProvider | None, model: Any,
                      agent: Agent | None) -> None:
    """Refuse before anything is stored what the chosen model or agent can't take."""
    def refuse(item: dict[str, Any], reason: str) -> None:
        raise HTTPException(status_code=400, detail=f"{item['name']}: {reason}")
    for item in items:
        kind = item["kind"]
        if agent is not None:
            if mode == "code":
                continue  # copied into the project: the agent opens it with its own tools
            if kind == "file":
                refuse(item, "この形式はChatでは送れません。Codeならプロジェクトに保存してエージェントに渡せます")
            if kind == "pdf" and not agent.id.startswith("claude_code"):
                refuse(item, "PDFをChatで受け取れるのはClaude Codeだけです。Codeならプロジェクトに保存して渡せます")
            continue
        if kind == "file":
            refuse(item, "この形式はモデルに送れません。画像・PDF・テキストのファイルを添付してください")
        if kind not in getattr(provider, "attachment_kinds", {"text"}):
            refuse(item, "この実行元にはこの形式を送れません" if kind != "pdf" else "この実行元にはPDFを送れません")
        if kind == "image" and model is not None and model.vision is False:
            refuse(item, "このモデルは画像に対応していません")


async def route_message(conversation_id: str, body: Send, state: Any) -> routing.Route:
    """The model for a message sent to the automatic routing. Nothing is stored yet."""
    attached = await run_in_threadpool(files.resolve, state.settings.omni_data_dir, body.attachments)

    def about() -> routing.Need:
        with state.sessions() as session:
            conversation = find(session, conversation_id)
            before = conversation.messages
            answers = [message for message in before if message.role == "assistant" and message.provider and message.model]
            last = answers[-1] if answers else None
            # What would really be sent: a summary stands for the turns it covers
            sent = chat_history(context_state.selected(before, conversation.context))
            failed = last is not None and (last.error or {}).get("code") in (*FALLBACK_CODES, "auth", "not_found")
            # What answered stays only while the user keeps to this way of routing: another choice starts anew
            same = {key: (conversation.target or {}).get(key) for key in ("provider", "model")} == {"provider": body.provider, "model": body.model}
            return routing.Need(
                mode=conversation.mode, text=body.text,
                history_chars=sum(len(part.get("text") or "") for turn in sent for part in as_parts(turn["content"])),
                attachments=frozenset(item["kind"] for item in attached),
                mcp_tools=conversation.mode == "chat" and bool(mcp_servers_for(state, conversation.mcp_off or [])),
                avoid=((last.provider, last.model),) if failed else (),
                previous=(last.provider, last.model) if last and same and not failed else None,
                keep_previous=conversation.mode == "code")

    return await routing.choose(state, await run_in_threadpool(about), body.model)


def executor_for(state: Any, mode: str, provider_id: str, model: str) -> tuple[ChatProvider | None, Agent | None, str]:
    """What takes a turn with this choice: a provider, or an agent with its own name for the model."""
    if provider_id in (*DIRECT_AGENTS, "agy") and provider_id in state.agents:
        agent = state.agents[provider_id]  # Codex, Claude Code, agy: Chat and Code
        if not agent.installed():
            raise HTTPException(status_code=400, detail="agent_not_installed")
        return None, agent, model
    if mode == "chat":
        provider = state.registry.get(provider_id)
        if provider is None:
            raise HTTPException(status_code=400, detail="provider_not_configured")
        return provider, None, model
    opencode: OpenCodeAgent | None = state.agents.get("opencode")
    if opencode is None or not opencode.installed():
        raise HTTPException(status_code=400, detail="code_needs_agent")
    if provider_id == FREE and state.settings.omni_allow_opencode_free:
        return None, opencode, model
    if provider_id in PROVIDER_IDS and state.registry.get(provider_id) is not None:
        return None, opencode, OpenCodeAgent.model_ref(provider_id, model)
    raise HTTPException(status_code=400, detail="code_needs_agent")


def handed_over(session: Session, conversation: Conversation, earlier: list[Message], agent: Agent, text: str) -> dict[str, Any]:
    """The conversation so far as `agent` needs it: all of it, or what its own session has not seen."""
    record = next((item for item in conversation.agent_sessions if item.agent == agent.id), None)
    native = record.native_id if record and not conversation.temporary else None
    unseen = [message for message in earlier if message.seq > record.synced_seq
              and not same_origin(message.native_origin, agent.id, native)] if native else earlier
    shared = context_state.selected(earlier, conversation.context, record.synced_seq if native else 0)
    if native:
        shared = [m for m in shared if not same_origin(m.native_origin, agent.id, native)]
    fresh = context_state.selected(earlier, conversation.context)
    return {"native": native, "count": len(unseen), "prompt": build_prompt(shared, text),
            "fresh_prompt": build_prompt(fresh, text), "unseen": turn_items(shared), "earlier": turn_items(fresh)}


@router.post("/{conversation_id}/messages", status_code=202)
async def send_message(conversation_id: str, body: Send, request: Request):
    async with request.app.state.external_sessions.lock:
        await request.app.state.external_sessions.sync(conversation_id, sending=True)
        return await _send_message(conversation_id, body, request)


async def _send_message(conversation_id: str, body: Send, request: Request, *, consume_inputs: set[str] | None = None):
    """Stores the user's message and starts the reply in the background. Follow it at /api/runs/{id}/events.

    Chat turns go to the chosen provider. Code turns go to an agent in the conversation's project:
    OpenCode runs API and local models (and its own free models when allowed). A message to the automatic
    routing goes on as if its choice had been made by hand; only the conversation keeps the user's choice."""
    state = request.app.state
    settings = state.settings
    runs: RunManager = state.runs
    if runs.active_for(conversation_id):
        raise HTTPException(status_code=409, detail="reply_in_progress")
    asked, route = body, None
    if body.provider == routing.ROUTER:
        try:
            route = await route_message(conversation_id, body, state)
        except routing.NoRoute as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        except files.AttachmentError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from exc
        effort = body.effort if body.effort in route.target.efforts else None
        body = body.model_copy(update={"provider": route.target.provider, "model": route.target.model, "effort": effort})

    def peek() -> tuple[str, str | None]:
        with state.sessions() as session:
            conversation = find(session, conversation_id)
            return conversation.mode, conversation.project

    mode, project = await run_in_threadpool(peek)
    if mode == "code" and (not project or not projects.exists(settings.omni_projects_dir, project)):
        raise HTTPException(status_code=400, detail="project_not_found")
    provider, agent, agent_model = executor_for(state, mode, body.provider, body.model)
    # The next ones in the routing's order, for when the service of the first does not answer
    others: list[tuple[Any, ChatProvider | None, Agent | None, str]] = []
    for item in route.fallbacks if route else ():
        try:
            others.append((item, *executor_for(state, mode, item.provider, item.model)))
        except HTTPException:
            continue
    model_info = await state.registry.model(body.provider, body.model) if provider else None
    if not body.text.strip() and not body.attachments:
        raise HTTPException(status_code=422, detail="メッセージを入力するか、ファイルを添付してください")
    try:
        attached = await run_in_threadpool(files.resolve, settings.omni_data_dir, body.attachments)
    except files.AttachmentError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    check_attachments(attached, mode, provider, model_info, agent)
    # What an agent receives: in Code the files are copied into the project and listed, in Chat text files are
    # written into the message and images (PDFs for Claude Code) go as the agent's own input.
    agent_text, agent_files = body.text, []
    if attached and (agent is not None or any(item[2] is not None for item in others)):
        if mode == "code":
            target = projects.project_path(settings.omni_projects_dir, project)
            try:
                where = await run_in_threadpool(files.copy_into, target, settings.omni_data_dir, attached)
            except (OSError, files.AttachmentError) as exc:
                raise HTTPException(status_code=409, detail="添付ファイルをプロジェクトに保存できませんでした") from exc
            agent_text = "\n\n".join(part for part in (body.text, files.listing(where, attached)) if part)
        else:
            texts = []
            for item in attached:
                if item["kind"] == "text":
                    data = await run_in_threadpool(files.read, settings.omni_data_dir, item["id"])
                    texts.append(files.text_part(item["name"], data.decode("utf-8", errors="replace")))
                else:
                    agent_files.append({**item, "path": str(files.path(settings.omni_data_dir, item["id"]))})
            agent_text = "\n\n".join(part for part in (body.text, *texts) if part) or "添付した画像を見てください。"

    def prepare() -> dict[str, Any]:
        with state.sessions.begin() as session:
            conversation = find(session, conversation_id)
            earlier = list(conversation.messages)
            if consume_inputs:
                conversation.pending_inputs = [item for item in conversation.pending_inputs if item["id"] not in consume_inputs]
            seq = (earlier[-1].seq if earlier else 0) + 1
            now = now_ms()
            content = ([{"type": "text", "text": body.text}] if body.text else []) + [files.block(item) for item in attached]
            user = Message(id=str(uuid.uuid4()), conversation_id=conversation.id, seq=seq, role="user",
                           content=content, mode=conversation.mode, created_at=now)
            reply = Message(id=str(uuid.uuid4()), conversation_id=conversation.id, seq=seq + 1, role="assistant",
                            content=[], provider=body.provider, model=body.model, agent=agent.id if agent else None,
                            mode=conversation.mode, status="streaming", created_at=now)
            conversation.messages.extend([user, reply])
            if not conversation.title:
                first_line = body.text.strip().splitlines()[0] if body.text.strip() else attached[0]["name"]
                conversation.title = first_line[:TITLE_LENGTH]
            conversation.target = {"provider": asked.provider, "model": asked.model, "effort": asked.effort}
            conversation.updated_at = now
            conversation.sort_key = max(conversation.sort_key, float(now))
            session.flush()
            prepared: dict[str, Any] = {"user": message_dict(user), "reply": message_dict(reply), "seq": reply.seq,
                                        "temporary": conversation.temporary, "approval_mode": conversation.approval_mode,
                                        "plan_mode": bool(conversation.plan_mode),
                                        "rules": list(conversation.allow_rules or []),
                                        "sessions": {item.agent: (item.native_id, item.synced_seq) for item in conversation.agent_sessions}}
            if route:
                # Without the native replay, which belongs to one model: for another one taking over
                prepared["plain_history"] = context_state.replay(earlier, conversation.context, None,
                    body.provider, body.model, body.system) + chat_history([user])
                prepared["imported"] = set(session.scalars(select(ExternalSession.agent).where(ExternalSession.conversation_id == conversation.id)))
            if agent is None:
                format = replay_format(provider, state.settings)
                checkpoint = (conversation.native_context or {}).get(context_state.native_key(body.provider, body.model, format))
                if mcp_servers_for(state, conversation.mcp_off or []):
                    checkpoint = None
                prepared["history"] = context_state.replay(earlier, conversation.context, checkpoint,
                    body.provider, body.model, body.system, format) + chat_history([user])
                prepared["mcp_off"] = list(conversation.mcp_off or [])
                return prepared
            prepared.update(handed_over(session, conversation, earlier, agent, agent_text))
            native = prepared["native"]
            external = session.scalar(select(ExternalSession).where(
                ExternalSession.conversation_id == conversation.id, ExternalSession.agent == agent.id,
                ExternalSession.native_id == native)) if native else None
            prepared["require_resume"] = bool(external and conversation.mode == "code"
                                                and conversation.project == external.project)
            if prepared["require_resume"]:
                external.pending = [*external.pending, {
                    "text": agent_text if agent.id == "codex" else prepared["prompt"],
                    "user": user.id, "assistant": reply.id}]
            return prepared

    prepared = await run_in_threadpool(prepare)
    reply_id = prepared["reply"]["id"]
    native_box = {"id": prepared.get("native"), "turn": None}
    external_sessions = state.external_sessions
    if prepared.get("require_resume"):
        others = []  # an imported session goes on in its own CLI or not at all
    others = [item for item in others if item[2] is None or item[2].id not in prepared["imported"]][:MAX_FALLBACKS]
    # What really answers: the automatic routing can move on to another model before the reply begins
    used: dict[str, Any] = {"provider": body.provider, "model": body.model, "effort": body.effort, "chat": provider, "agent": agent,
                            "agent_model": agent_model, "request": None, "token": None}

    def model_used(usage: dict | None) -> str:
        same_service = [item.model for item, *_ in others if item.provider == used["provider"]]
        return used["model"] if used["agent"] else routing.answered(state, used["provider"], used["model"], usage, same_service)

    def store_native(session) -> None:
        name = used["agent"].id
        record = session.scalar(select(AgentSession).where(AgentSession.conversation_id == conversation_id,
                                                           AgentSession.agent == name))
        if record is None:
            session.add(AgentSession(conversation_id=conversation_id, agent=name, native_id=native_box["id"],
                                     synced_seq=prepared["seq"]))
        else:
            record.native_id, record.synced_seq = native_box["id"], prepared["seq"]

    def save(status: str, content: list[dict], usage: dict | None, error: dict | None) -> None:
        try:
            _save(status, content, usage, error)
            log_run(status, usage, error)
        finally:
            if used["token"]:
                external_sessions.end_send(used["token"])

    def _save(status: str, content: list[dict], usage: dict | None, error: dict | None) -> None:
        agent = used["agent"]
        with state.sessions.begin() as session:
            message = session.get(Message, reply_id)
            if message is not None:
                message.status, message.content, message.usage, message.error = status, content, usage, error
                message.provider, message.model, message.agent = used["provider"], model_used(usage), agent.id if agent else None
                if agent is not None and native_box["id"] and native_box["turn"] and not prepared["temporary"]:
                    message.native_origin = {**origin(agent.id, native_box["id"]), "turn": native_box["turn"]}
            if prepared.get("require_resume"):
                external = session.scalar(select(ExternalSession).where(
                    ExternalSession.conversation_id == conversation_id, ExternalSession.agent == agent.id))
                if external:
                    pending = []
                    for item in external.pending:
                        if item["assistant"] == reply_id:
                            if native_box["turn"]:
                                item = {**item, "native_turn": native_box["turn"]}
                            elif agent.id == "codex":
                                continue  # turn/start failed: there is no native turn to reconcile
                        pending.append(item)
                    external.pending = pending
            if agent is None:
                sent: ChatRequest = used["request"]
                if status == "complete" and sent.replay_messages is not None and not sent.tools:
                    conversation = session.get(Conversation, conversation_id)
                    format = replay_format(used["chat"], state.settings)
                    checkpoint = {"provider": used["provider"], "model": used["model"], "system": body.system,
                        "format": format, "through_seq": prepared["seq"], "fingerprint": context_state.fingerprint(conversation.messages),
                        "messages": sent.replay_messages}
                    key = context_state.native_key(used["provider"], used["model"], format)
                    conversation.native_context = {**(conversation.native_context or {}), key: checkpoint}
                return
            if prepared["temporary"] or not native_box["id"]:
                return
            store_native(session)

    def log_run(status: str, usage: dict | None, error: dict | None) -> None:
        if prepared["temporary"] or status not in ("complete", "error"):
            return
        try:
            in_tok = int((usage or {}).get("inputTokens") or 0)
            out_tok = int((usage or {}).get("outputTokens") or 0)
            answered_by = model_used(usage)
            tok = f"入力{in_tok} / 出力{out_tok}" if (in_tok or out_tok) else ""
            summary = f"{used['provider']}/{answered_by}" + (f" · {tok}" if tok else "")
            if status == "error" and error:
                summary += f" · エラー: {error.get('message') or error.get('code') or 'unknown'}"
            title = (body.text.strip().splitlines()[0] if body.text.strip() else "応答")[:120]
            shared_log.append(
                settings.omni_data_dir,
                kind="run",
                project=project,
                source=used["provider"],
                title=title,
                summary=summary,
                meta={"status": status, "provider": used["provider"], "model": answered_by,
                      **({"route": {"profile": asked.model, "reason": (usage or {}).get("routeReason")}} if route else {}),
                      "effort": used["effort"], "conversation_id": conversation_id, "usage": usage or {}},
            )
        except Exception:
            log.exception("recording shared log for %s failed", conversation_id)

    async def after_finish(finished: Run) -> None:
        # Serialized with ordinary sends, refreshes and cancelling queue entries.
        async with external_sessions.lock:
            with state.sessions() as session:
                conversation = session.get(Conversation, conversation_id)
                if conversation is None:
                    return
                queued = [item for item in conversation.pending_inputs
                          if item["run_id"] == finished.id and item["status"] == "queued"]
                unchanged = conversation.mode == mode and conversation.project == project
            if not queued:
                return
            if finished.status == "complete" and unchanged and not runs.active_for(conversation_id):
                try:
                    await external_sessions.sync(conversation_id, sending=True)
                    await _send_message(conversation_id,
                        asked.model_copy(update={"text": "\n\n".join(item["text"] for item in queued), "attachments": []}),
                        request, consume_inputs={item["id"] for item in queued})
                    return
                except Exception:
                    log.exception("starting queued input for %s failed", conversation_id)
            with state.sessions.begin() as session:
                conversation = session.get(Conversation, conversation_id)
                if conversation:
                    conversation.pending_inputs = [
                        {**item, "status": "returned"} if item["run_id"] == finished.id else item
                        for item in conversation.pending_inputs]

    run_budget = RunBudget().effective(settings.omni_run_max_seconds, settings.omni_run_max_tokens, settings.omni_run_max_cost_usd)

    rules: list[dict[str, Any]] = prepared["rules"]
    if mode == "code":
        cwd = projects.project_path(settings.omni_projects_dir, project)
    else:  # agents chat in an empty folder of their own
        cwd = settings.omni_data_dir / "agent-chat"
    # The routing only chose among models that take tools when there are any
    servers = mcp_servers_for(state, prepared["mcp_off"]) if hasattr(provider, "tool_results") else []
    always = {f"{server['id']}/{tool}" for server in servers for tool in server.get("always_allow", [])}

    def decide(permission):
        if used["agent"] is None:
            return policy.decide_mcp(permission, rules, settings, always)
        return policy.decide(permission, prepared["approval_mode"], rules, settings, cwd)

    def on_session(session_id: str) -> None:
        changed = native_box["id"] != session_id
        native_box["id"] = session_id
        if prepared["temporary"]:
            return
        if changed:
            # Store the id now, not when the reply ends: the CLI has already written the session to disk
            # and discovery would otherwise import it as a second conversation.
            try:
                with state.sessions.begin() as session:
                    if session.get(Conversation, conversation_id) is not None:
                        store_native(session)
            except Exception:
                log.exception("storing the session id of %s failed", conversation_id)  # save() retries at the end
        external_sessions.claim(used["token"], used["agent"].id, session_id)

    def on_turn_id(turn_id: str) -> None:
        native_box["turn"] = turn_id

    def on_plan(active: bool) -> None:
        # The agent entered plan mode itself, or the user approved its plan: later turns continue in that mode
        try:
            with state.sessions.begin() as session:
                conversation = session.get(Conversation, conversation_id)
                if conversation is not None:
                    conversation.plan_mode = active
        except Exception:
            log.exception("storing plan mode of %s failed", conversation_id)

    def get_ready() -> None:
        """For what is in `used`, right before it starts."""
        if used["agent"] is None:
            chat, history = used["chat"], prepared["history"] if used["chat"] is provider and used["model"] == body.model else prepared["plain_history"]
            used["request"] = ChatRequest(model=used["model"], messages=history, system=body.system, effort=used["effort"],
                                          data_dir=settings.omni_data_dir, web_search=chat_web_search(chat, settings))
            return
        if mode == "chat":
            cwd.mkdir(parents=True, exist_ok=True)
        if not prepared["temporary"]:
            used["token"] = external_sessions.begin_send(used["agent"].id, cwd)

    def leave_session(failed: str, following: Agent | None) -> dict[str, Any]:
        """The agent that gave up has not seen this turn answered: its session is as far as it was before (a new one
        has seen nothing for sure). Returns what the following agent needs to know."""
        with state.sessions.begin() as session:
            conversation = find(session, conversation_id)
            for record in conversation.agent_sessions:
                if record.agent == failed:
                    native, seen = prepared["sessions"].get(failed, (None, 0))
                    record.synced_seq = seen if record.native_id == native else 0
            earlier = [message for message in conversation.messages if message.seq < prepared["seq"] - 1]
            return handed_over(session, conversation, earlier, following, agent_text) if following else {}

    async def move_on(run: Run, item: Any, chat: ChatProvider | None, following: Agent | None, following_model: str) -> None:
        if used["agent"] is not None:
            run.set_steer(None)
            if used["token"]:
                external_sessions.end_send(used["token"])
        if used["agent"] is not None or following is not None:
            prepared.update(await run_in_threadpool(leave_session, used["agent"].id if used["agent"] else "", following))
        native_box.update(id=prepared["native"] if following else None, turn=None)
        used.update(provider=item.provider, model=item.model, effort=asked.effort if asked.effort in item.efforts else None,
                    chat=chat, agent=following, agent_model=following_model, request=None, token=None)
        get_ready()

    async def answer(run: Run, tools: mcp_tools.ToolSet | None):
        """One model for the whole reply, tool rounds included. Another one only takes over while nothing has come:
        no text, no tool call, no question to the user."""
        spent = 0.0  # by those that gave up
        for number, following in enumerate([*others, None]):
            current: Agent | None = used["agent"]
            begun, cost, handover = False, spent, None

            async def ask(permission):
                nonlocal begun
                begun = True
                return await run.ask(permission)

            if route:
                yield route_update(used["provider"], used["model"], f"{route.reason} · 混雑・上限のため切り替え" if number else route.reason)
            if current is None:
                request_: ChatRequest = used["request"]
                info = await state.registry.model(used["provider"], used["model"]) if number else model_info
                if route:
                    request_.fallback_models = [item.model for item, *_ in others[number:] if item.provider == used["provider"]]
                stream = (mcp_tools.chat_with_tools(used["chat"], request_, info, tools, ask) if tools is not None
                          else used["chat"].stream(request_, info))
            else:
                if prepared["count"]:
                    handover = {"sessionUpdate": "handover", "agent": current.label, "count": prepared["count"]}
                    if following is None:
                        yield handover
                        handover = None
                stream = current.run(Turn(
                    conversation_id=conversation_id, mode=mode, cwd=cwd, model=used["agent_model"], text=agent_text,
                    prompt=prepared["prompt"], fresh_prompt=prepared["fresh_prompt"], unseen=prepared["unseen"],
                    earlier=prepared["earlier"], native_session=native_box["id"], temporary=prepared["temporary"],
                    effort=used["effort"], ask_permission=ask, on_session=on_session,
                    require_resume=prepared.get("require_resume", False), on_turn_id=on_turn_id,
                    on_input_ready=run.set_steer, attachments=agent_files,
                    plan=mode == "code" and prepared.get("plan_mode", False), on_plan=on_plan))
            try:
                async for update in stream:
                    kind = update.get("sessionUpdate")
                    if kind == "usage_update":
                        if isinstance(update.get("costUsd"), (int, float)):
                            cost = spent + update["costUsd"]
                            update = {**update, "costUsd": cost}
                        yield update
                        continue
                    if current is None and kind == "tool_call" and update.get("status") == "failed" and str(update.get("title")).startswith("MCP: "):
                        if not number:  # said once, before the first model was asked
                            yield update
                        continue
                    begun = True
                    if handover:  # not before it is sure that this agent answers
                        yield handover
                        handover = None
                    yield update
                return
            except ProviderError as exc:
                told = any(data.get("sessionUpdate") == "user_message_chunk" for _, name, data in run.events if name == "update")
                if following is None or begun or told or exc.code not in FALLBACK_CODES:
                    raise
                log.info("routing moves on from %s/%s: %s", used["provider"], used["model"], exc.code)
            finally:
                if close := getattr(stream, "aclose", None):
                    await close()  # a reply stopped here must not keep its connection open
            spent = cost
            await move_on(run, *following)

    async def reply_stream(run: Run):
        if not servers:
            async for update in answer(run, None):
                yield update
            return
        async with mcp_tools.ToolSet(servers, load_secret(settings)) as tools:
            async for update in answer(run, tools):
                yield update

    get_ready()
    run = runs.start(conversation_id, reply_id, reply_stream, save, decide=decide, budget=run_budget)
    run.after_finish = after_finish
    run.rules = rules
    return {"run_id": run.id, "user_message": prepared["user"], "assistant_message": prepared["reply"]}


class CompactContext(BaseModel):
    provider: str
    model: str = Field(min_length=1, max_length=200)
    keep_turns: int = Field(default=3, ge=1, le=20)


@router.post("/{conversation_id}/context")
async def compact_context(conversation_id: str, body: CompactContext, request: Request):
    import asyncio
    from ..agents.base import Decision
    state = request.app.state
    async with state.external_sessions.lock:
        if state.runs.active_for(conversation_id):
            raise HTTPException(409, "返答が終わってから圧縮してください")
        error = await state.external_sessions.sync(conversation_id)
        if error:
            raise HTTPException(409, error)
        with state.sessions() as session:
            conversation = find(session, conversation_id)
            messages = list(conversation.messages)
            user_indices = [i for i, m in enumerate(messages) if m.role == "user"]
            if len(user_indices) <= body.keep_turns:
                raise HTTPException(400, "圧縮する古い会話がありません。直近の会話は原文で残します")
            prefix = messages[:user_indices[-body.keep_turns]]
            snapshot = context_state.fingerprint(messages)
            through = prefix[-1].seq
            previous_context = conversation.context
            previous = conversation.context if context_state.valid(conversation.context, messages) else None
            text = previous["text"] if previous and previous["through_seq"] <= through else ""
            source = context_state.source_text([m for m in prefix if not text or m.seq > previous["through_seq"]])
    order = [(body.provider, body.model)]
    if body.provider == routing.ROUTER:
        try:  # a summary is easy work: a light model
            chosen = await routing.choose(state, routing.Need(role="compact", text=source[:24000]), body.model)
        except routing.NoRoute as exc:
            raise HTTPException(400, exc.message) from exc
        order = [item.key for item in (chosen.target, *chosen.fallbacks[:MAX_FALLBACKS])]

    def summarizer(provider_id: str) -> tuple[ChatProvider | None, Agent | None]:
        agent = state.agents.get(provider_id) if provider_id in (*DIRECT_AGENTS, "agy") else None
        return state.registry.get(provider_id), agent if agent and agent.installed() else None

    order = [key for key in order if any(summarizer(key[0]))]
    if not order:
        raise HTTPException(400, "要約に使える実行元を選んでください")
    if len(source) > 1_000_000:
        raise HTTPException(400, "履歴が大きすぎます。会話を分岐して範囲を小さくしてください")
    usage: dict[str, Any] = {"inputTokens": 0, "outputTokens": 0}
    limit = BudgetTracker(RunBudget().effective(global_max_cost_usd=state.settings.omni_run_max_cost_usd))
    written_by = order[0]

    async def deny(_):
        return Decision("deny", message="Summarization only; tools are disabled.")

    def check_cost(turn: dict[str, Any] | None = None, *, starting: bool = False) -> None:
        """The limit is for the whole summary, like for a reply."""
        if stopped := limit.check_cost(add_usage(dict(usage), turn).get("costUsd"), starting=starting):
            raise HTTPException(400, f"{stopped.message}。元の履歴は保持されています")

    async def summarize(key: tuple[str, str], prompt: str) -> tuple[str, dict[str, Any]]:
        provider, agent = summarizer(key[0])
        if provider:
            query = ChatRequest(model=key[1], messages=[{"role": "user", "content": prompt}])
            stream = provider.stream(query, await state.registry.model(*key))
        else:
            cwd = state.settings.omni_data_dir / "agent-chat"
            cwd.mkdir(parents=True, exist_ok=True)
            turn = Turn(conversation_id=conversation_id, mode="chat", cwd=cwd, model=key[1],
                text=prompt, prompt=prompt, fresh_prompt=prompt, unseen=[], earlier=[], native_session=None,
                temporary=True, effort=None, ask_permission=deny, on_session=lambda _: None)
            stream = agent.run(turn)
        result, seen = "", {}  # an agent reports its usage again and again: the newest numbers count
        try:
            async for update in stream:
                if update.get("sessionUpdate") == "agent_message_chunk":
                    result += update.get("content", {}).get("text", "")
                elif update.get("sessionUpdate") == "usage_update":
                    seen = blocks.merge_usage(seen, update)
                    check_cost(seen)
        finally:
            add_usage(usage, seen)  # also what an answer that broke off has cost
            if close := getattr(stream, "aclose", None):
                await close()
        return result, seen

    try:
        async with asyncio.timeout(600):
            for offset in range(0, len(source), 24000):
                prompt = context_state.SUMMARY_INSTRUCTIONS + "\n\nExisting handover:\n" + text + "\n\nTranscript continuation:\n" + source[offset:offset + 24000]
                while True:
                    check_cost(starting=True)
                    try:
                        result, seen = await summarize(order[0], prompt)
                        break
                    except ProviderError as exc:
                        if len(order) == 1 or exc.code not in FALLBACK_CODES:
                            raise
                        log.info("the summary moves on from %s/%s: %s", *order[0], exc.code)
                        order.pop(0)  # the others go on with the rest, too
                if not result.strip() or len(result) > 12000:
                    raise HTTPException(502, "要約を生成できませんでした。元の履歴は保持されています")
                text = result.strip()
                written_by = (order[0][0], routing.answered(state, *order[0], seen))
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("summary failed: %s", type(exc).__name__)
        raise HTTPException(502, "要約に失敗しました。元の履歴は保持されています") from exc
    async with state.external_sessions.lock:
        with state.sessions.begin() as session:
            conversation = find(session, conversation_id)
            if (state.runs.active_for(conversation_id) or context_state.fingerprint(conversation.messages) != snapshot
                    or conversation.context != previous_context):
                raise HTTPException(409, "処理中に会話が更新されました。もう一度圧縮してください")
            conversation.context = {"text": text, "through_seq": through,
                "fingerprint": context_state.fingerprint(prefix), "provider": written_by[0], "model": written_by[1],
                "usage": usage, "created_at": now_ms(), "source_chars": len(context_state.source_text(prefix))}
            # Native replay is derived from the old prefix; rebuild it from the new portable summary.
            conversation.native_context = None
            return conversation.context


@router.delete("/{conversation_id}/context")
async def clear_context(conversation_id: str, request: Request):
    state = request.app.state
    async with state.external_sessions.lock:
        if state.runs.active_for(conversation_id):
            raise HTTPException(409, "返答が終わってから変更してください")
        with state.sessions.begin() as session:
            conversation = find(session, conversation_id)
            conversation.context = None
            conversation.native_context = None
    return {"ok": True}


@router.post("/{conversation_id}/context/native")
async def compact_native_context(conversation_id: str, body: CompactContext, request: Request):
    import asyncio
    state = request.app.state
    # Serializes with sending and imported-session synchronization, including CLI mutations.
    async with state.external_sessions.lock:
        if state.runs.active_for(conversation_id):
            raise HTTPException(409, "返答が終わってから圧縮してください")
        with state.sessions() as session:
            conversation = find(session, conversation_id)
            if body.provider == routing.ROUTER:  # the model whose context it is: the one that answered last
                last = next((m for m in reversed(conversation.messages) if m.role == "assistant" and m.provider and m.model), None)
                if last is None:
                    raise HTTPException(400, "圧縮する会話がありません")
                body = body.model_copy(update={"provider": last.provider, "model": last.model})
            provider = state.registry.get(body.provider)
            key = context_state.native_key(body.provider, body.model, replay_format(provider, state.settings))
            checkpoint = (conversation.native_context or {}).get(key)
            record = next((r for r in conversation.agent_sessions if r.agent == body.provider), None)
            native_id = record.native_id if record else None
            cwd = projects.project_path(state.settings.omni_projects_dir, conversation.project) if conversation.project else state.settings.omni_data_dir / "agent-chat"
            snapshot = context_state.fingerprint(conversation.messages)
            through = conversation.messages[-1].seq if conversation.messages else 0
            temporary = conversation.temporary
            checkpoint_valid = context_state.valid(checkpoint, conversation.messages) and checkpoint.get("through_seq") == through
        provider = state.registry.get(body.provider)
        agent = state.agents.get(body.provider)
        try:
            async with asyncio.timeout(150):
                if provider and hasattr(provider, "compact"):
                    if not checkpoint_valid or checkpoint["provider"] != body.provider or checkpoint["model"] != body.model:
                        raise HTTPException(400, "この実行元・モデルで会話を続けてから圧縮してください")
                    query = ChatRequest(model=body.model, messages=checkpoint["messages"], system=checkpoint.get("system"),
                                        data_dir=state.settings.omni_data_dir,
                                        # The checkpoint key includes the tool set, so it matches the current one
                                        web_search=chat_web_search(provider, state.settings))
                    compacted = await provider.compact(query, await state.registry.model(body.provider, body.model))
                    with state.sessions.begin() as session:
                        conversation = find(session, conversation_id)
                        if context_state.fingerprint(conversation.messages) != snapshot:
                            raise HTTPException(409, "会話が更新されました")
                        conversation.native_context = {**(conversation.native_context or {}), key: {**checkpoint, "messages": compacted}}
                elif agent and hasattr(agent, "compact") and agent.installed() and native_id and not temporary:
                    if not state.settings.omni_allow_native_session_changes:
                        raise HTTPException(403, "CLIのセッション変更は無効です")
                    await agent.compact(native_id, cwd)
                else:
                    raise HTTPException(400, "この実行元では専用の圧縮に対応していません。共通要約を使ってください")
        except HTTPException:
            raise
        except Exception as exc:
            log.warning("native compaction failed: %s", type(exc).__name__)
            raise HTTPException(502, "専用の圧縮に失敗しました。モデル・CLIの対応状況を確認してください") from exc
    return {"ok": True}

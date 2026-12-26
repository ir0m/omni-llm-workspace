"""Application runtime wiring for durable workflows: SQLite checkpointer, runtime adapter, and manager."""

from __future__ import annotations

import asyncio
import copy
import logging
import subprocess
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from . import blocks, checkpoints, project_context, routing, shared_log, workflow_output
from .agents import policy
from .agents.base import Decision, PermissionRequest, Turn
from .agents.opencode import FREE, PROVIDER_IDS
from .db import now_ms
from .engine.graph import StateGraphRunner, StepRecord, WorkflowSnapshot
from .engine.harness import BudgetExceededError, BudgetTracker, RunBudget, VerifyContract, VerifyResult, add_usage, git_state_hash, run_verify
from .engine.loop import TurnOutcome
from .engine.presets import ModelTarget, build_preset_graph
from .engine.router import FALLBACK_CODES, MAX_FALLBACKS, same_model
from .events import route_update
from .files import FileError, ProjectFiles
from .models import AppSetting, Conversation, WorkflowRun, WorkflowStep
from .projects import check_name, project_path
from .providers.base import ChatRequest, ProviderError

log = logging.getLogger(__name__)
WORKTREE_PREFIX = "worktree:"
KEEP_STREAMS_SECONDS = 15 * 60


class SqlCheckpointStore:
    """SQLite-backed CheckpointStore persisting graph state and idempotent step records."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions

    def _to_snapshot(self, row: WorkflowRun) -> WorkflowSnapshot:
        steps = [
            StepRecord(
                step_seq=step.step_seq,
                node_id=step.node_id,
                node_type=step.node_type,
                idempotency_key=step.idempotency_key,
                status=step.status,
                summary=step.summary,
                result=copy.deepcopy(step.result),
                usage=copy.deepcopy(step.usage),
                started_at=step.started_at,
                finished_at=step.finished_at,
            )
            for step in sorted(row.steps, key=lambda item: item.step_seq)
        ]
        return WorkflowSnapshot(
            id=row.id,
            kind=row.kind,
            title=row.title,
            project=row.project,
            conversation_id=row.conversation_id,
            status=row.status,
            current_node=row.current_node,
            step_seq=row.step_seq,
            state=copy.deepcopy(row.state or {}),
            config=copy.deepcopy(row.config or {}),
            pending_gate=copy.deepcopy(row.pending_gate),
            usage=add_usage({}, row.usage),
            error=copy.deepcopy(row.error),
            created_at=row.created_at,
            updated_at=row.updated_at,
            steps=steps,
        )

    def load(self, workflow_id: str) -> WorkflowSnapshot | None:
        with self.sessions() as session:
            row = session.get(WorkflowRun, workflow_id)
            if row is None:
                return None
            return self._to_snapshot(row)

    def list(self, *, project: str | None = None, limit: int = 50) -> list[WorkflowSnapshot]:
        with self.sessions() as session:
            query = select(WorkflowRun).order_by(WorkflowRun.updated_at.desc()).limit(limit)
            if project:
                query = query.where(WorkflowRun.project == project)
            return [self._to_snapshot(row) for row in session.scalars(query)]

    def create(self, snapshot: WorkflowSnapshot) -> WorkflowSnapshot:
        now = now_ms()
        with self.sessions.begin() as session:
            row = WorkflowRun(
                id=snapshot.id,
                kind=snapshot.kind,
                title=snapshot.title[:200],
                project=snapshot.project,
                conversation_id=snapshot.conversation_id,
                status=snapshot.status,
                current_node=snapshot.current_node,
                step_seq=snapshot.step_seq,
                state=copy.deepcopy(snapshot.state),
                config=copy.deepcopy(snapshot.config),
                pending_gate=copy.deepcopy(snapshot.pending_gate),
                usage=copy.deepcopy(snapshot.usage),
                error=copy.deepcopy(snapshot.error),
                created_at=now,
                updated_at=now,
            )
            session.add(row)
        return self.load(snapshot.id) or snapshot

    def save(self, snapshot: WorkflowSnapshot) -> None:
        now = now_ms()
        with self.sessions.begin() as session:
            row = session.get(WorkflowRun, snapshot.id)
            if row is None:
                return
            row.status = snapshot.status
            row.current_node = snapshot.current_node
            row.step_seq = snapshot.step_seq
            row.state = copy.deepcopy(snapshot.state)
            row.pending_gate = copy.deepcopy(snapshot.pending_gate)
            row.usage = copy.deepcopy(snapshot.usage)
            row.error = copy.deepcopy(snapshot.error)
            row.updated_at = now

    def configure(self, workflow_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        """The settings are the user's: `save` leaves them alone, so a running graph never undoes a change."""
        with self.sessions.begin() as session:
            row = session.get(WorkflowRun, workflow_id)
            if row is None:
                return None
            row.config = {**copy.deepcopy(row.config or {}), **copy.deepcopy(changes)}
            row.updated_at = now_ms()
            return copy.deepcopy(row.config)

    def find_step(self, idempotency_key: str) -> StepRecord | None:
        with self.sessions() as session:
            row = session.scalar(select(WorkflowStep).where(WorkflowStep.idempotency_key == idempotency_key))
            if row is None:
                return None
            return StepRecord(
                step_seq=row.step_seq,
                node_id=row.node_id,
                node_type=row.node_type,
                idempotency_key=row.idempotency_key,
                status=row.status,
                summary=row.summary,
                result=copy.deepcopy(row.result),
                usage=copy.deepcopy(row.usage),
                started_at=row.started_at,
                finished_at=row.finished_at,
            )

    def upsert_step(self, workflow_id: str, record: StepRecord) -> None:
        with self.sessions.begin() as session:
            row = session.scalar(select(WorkflowStep).where(WorkflowStep.idempotency_key == record.idempotency_key))
            if row is None:
                session.add(
                    WorkflowStep(
                        workflow_id=workflow_id,
                        step_seq=record.step_seq,
                        node_id=record.node_id,
                        node_type=record.node_type,
                        idempotency_key=record.idempotency_key,
                        status=record.status,
                        summary=record.summary,
                        result=copy.deepcopy(record.result),
                        usage=copy.deepcopy(record.usage),
                        started_at=record.started_at,
                        finished_at=record.finished_at,
                    )
                )
            else:
                row.status = record.status
                row.summary = record.summary
                row.result = copy.deepcopy(record.result)
                row.usage = copy.deepcopy(record.usage)
                row.finished_at = record.finished_at


@dataclass
class LiveTurn:
    """One turn of a model in a workflow, as the screen shows it."""

    meta: dict[str, Any]
    prompt: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: str = "running"
    blocks: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    # Who allowed what: {"title", "kind", "outcome", "automatic", "reason"}
    decisions: list[dict[str, Any]] = field(default_factory=list)
    started_at: int = field(default_factory=now_ms)
    finished_at: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"type": "turn", "id": self.id, **self.meta, "status": self.status, "prompt": self.prompt,
                "blocks": self.blocks, "usage": self.usage or None, "error": self.error, "decisions": self.decisions,
                "started_at": self.started_at, "finished_at": self.finished_at}


@dataclass
class PendingAsk:
    workflow_id: str
    title: str
    project: str
    node_id: str
    request: PermissionRequest
    future: asyncio.Future
    cwd: Any
    place: str = ""  # the folder the turn works in: the project or a copy of it
    task: int | None = None  # which of the parallel tasks


def proposed_text(request: PermissionRequest) -> str:
    """A plan an agent wants to hand over by a tool: its plan tool, or a new Markdown file (which stays unwritten)."""
    if request.plan:
        return request.plan
    if request.kind != "edit" or not request.diff or not any(path.lower().endswith(".md") for path in request.paths):
        return ""
    lines = [line for line in request.diff.splitlines() if not line.startswith(("---", "+++", "@@", "diff ", "index ", "new file"))]
    # Only a whole new file is a text of its own; a change to an existing one is not
    return "\n".join(line[1:] for line in lines) if lines and all(line.startswith("+") for line in lines) else ""


def proposal_from(proposals: list[str], content: list[dict[str, Any]]) -> str:
    if proposals:
        return proposals[-1]
    entries = next((block.get("entries") or [] for block in content if block.get("type") == "plan"), [])
    return "\n".join(f"- {entry['content']}" for entry in entries if entry.get("content"))


def commands_run(content: list[dict[str, Any]], refused: set[str]) -> list[str]:
    """The commands that ran to their end, also those that failed; not the refused ones."""
    return [str(block["command"]) for block in content if block.get("type") == "tool_call" and block.get("command")
            and block.get("kind") == "execute" and block.get("status") in ("completed", "failed") and block.get("id") not in refused]


class AppWorkflowRuntime:
    """Connects pure graph presets to existing providers, agents, policy gates, scripts_runner, and worktrees."""

    def __init__(self, app_state: Any, *, approval_mode: str | None = None, manager: WorkflowManager | None = None) -> None:
        self.state = app_state
        self.approval_mode = approval_mode
        self.manager = manager
        self.spent: dict[str, float] | None = None  # dollars, by turn; "" is what the steps before had cost

    def _spent(self, workflow_id: str) -> dict[str, float]:
        """What the graph has cost so far, also by turns that run at the same time. One runtime serves one graph."""
        if self.spent is None:
            snap = SqlCheckpointStore(self.state.sessions).load(workflow_id) if workflow_id else None
            self.spent = {"": float((snap.usage if snap else {}).get("costUsd") or 0.0)}
        return self.spent

    async def run_turn(
        self,
        *,
        project: str,
        target: ModelTarget,
        prompt: str,
        mode: str,
        fresh_session: bool,
        budget: RunBudget | None,
        metadata: dict[str, Any],
    ) -> TurnOutcome:
        """The turn on the target; with the automatic routing on the model that suits the step, or the next one
        when that model's service does not answer."""
        given = {"project": project, "prompt": prompt, "mode": mode, "fresh_session": fresh_session, "budget": budget, "metadata": metadata}
        if target.provider != routing.ROUTER:
            return await self._run_turn(target=target, **given)
        node = str(metadata.get("node_id") or "")
        need = routing.Need(
            mode="code" if mode in ("code", "verify") else "chat", text=prompt, role=routing.ROLES.get(node, node),
            # The verifier's "attempt" counts its rounds; only a try after a failed check calls for more
            attempt=int(metadata.get("attempt") or 1), escalate=bool(metadata.get("escalate")),
            exclude_models=tuple(metadata.get("exclude_models") or ()), checked=bool(metadata.get("checked")))
        try:
            route = await routing.choose(self.state, need, target.model)
        except routing.NoRoute as exc:
            return TurnOutcome(status="error", error={"code": "no_route", "message": exc.message})
        reason, before = route.reason, {}
        for number, chosen in enumerate([route.target, *route.fallbacks[:MAX_FALLBACKS]]):
            if number:
                reason = f"{route.reason} · {why}"
            effort = target.effort if target.effort in chosen.efforts else None
            outcome = await self._run_turn(target=ModelTarget(chosen.provider, chosen.model, effort), reason=reason, **given)
            answered_by = str(outcome.usage.get("resolvedModel") or chosen.model)
            if outcome.status == "error" and outcome.untouched and (outcome.error or {}).get("code") in FALLBACK_CODES:
                why = "混雑・上限のため切り替え"
            elif outcome.status == "complete" and need.exclude_models and same_model(answered_by, need.exclude_models[-1]["model"]):
                # The service had another model answer than the one it was asked for: its own work is no check
                why = "実装と同じモデルが答えたため切り替え"
                outcome = TurnOutcome(status="error", usage=outcome.usage, error={
                    "code": "same_model", "message": f"実装と同じモデル（{answered_by}）が答えたため、確認として使えません。別のモデルを担当に選んでください"})
            else:
                break
            before = add_usage(before, outcome.usage)  # paid for all the same
        else:
            return replace(outcome, usage={**outcome.usage, **before})
        return replace(outcome, usage={**outcome.usage, **add_usage(before, outcome.usage)})

    async def _run_turn(
        self,
        *,
        project: str,
        target: ModelTarget,
        prompt: str,
        mode: str,
        fresh_session: bool,
        budget: RunBudget | None,
        metadata: dict[str, Any],
        reason: str = "",
    ) -> TurnOutcome:
        """`reason`: why the automatic routing took this target. `mode`: "chat" only reads, "code" works on the files, "verify" runs commands but edits nothing."""
        settings = self.state.settings
        works = mode in ("code", "verify")
        effective = (budget or RunBudget()).effective(settings.omni_run_max_seconds, settings.omni_run_max_tokens, settings.omni_run_max_cost_usd)
        tracker = BudgetTracker(effective) if effective.active() else None
        workflow_id = str(metadata.get("workflow_id") or "")
        spent = self._spent(workflow_id) if effective.max_cost_usd else {}
        # Time and tokens are limited by the turn, money for the graph as a whole
        if tracker is not None and (used_up := tracker.check_cost(sum(spent.values()), starting=True)):
            return TurnOutcome(status="error", error=used_up.to_error_dict())
        cwd = project_path(settings.omni_projects_dir, project).resolve()

        agent = self.state.agents.get(target.provider)
        agent_model = target.model
        if agent is None and works:
            # The same choice as in a conversation: OpenCode edits files for its free models and for API/local models
            opencode = self.state.agents.get("opencode")
            allowed = target.provider in PROVIDER_IDS or (target.provider == FREE and settings.omni_allow_opencode_free)
            if allowed and opencode and opencode.installed():
                agent = opencode
                agent_model = opencode.model_ref(target.provider, target.model)

        # Planning and reviewing need to see the project: by the agent's own reading tools, or as text in the prompt
        reads = not works and bool(getattr(agent, "can_read_files", False))
        if reads:
            prompt += "\n\nこのプロジェクトのファイルは読めます。必要なファイルを読んで、実際の内容にもとづいて答えてください（編集とコマンドの実行はできません）。"
        elif not works:
            shown = await asyncio.to_thread(project_context.describe, cwd, settings, prompt)
            prompt += f"\n\n{shown}" if shown else ""

        live = LiveTurn(
            {"step_seq": metadata.get("step_seq"), "node_id": metadata.get("node_id"), "attempt": metadata.get("attempt"),
             "task": metadata.get("task"), "part": metadata.get("part"), "project": project, "provider": target.provider, "model": target.model},
            prompt,
        )
        if works and workflow_id:
            await self._checkpoint(cwd, workflow_id, live, project)
        content = live.blocks
        proposals: list[str] = []
        refused: set[str] = set()  # tool calls that never ran
        usage: dict[str, Any] = {}

        def emit(name: str, data: dict[str, Any]) -> None:
            if self.manager is not None:
                self.manager.emit(workflow_id, name, data)

        def take(update: dict[str, Any]) -> None:
            nonlocal usage
            if update.get("sessionUpdate") == "usage_update":
                usage = blocks.merge_usage(usage, update)
                spent[live.id] = float(usage.get("costUsd") or 0.0)
            else:
                blocks.apply(content, update)
            emit("turn_update", {"id": live.id, "update": update})

        async def recorded(iterator: AsyncIterator[dict[str, Any]]) -> TurnOutcome:
            if self.manager is not None:
                self.manager.turns.setdefault(workflow_id, {})[live.id] = live
            emit("turn", copy.deepcopy(live.to_dict()))
            if reason:
                take(route_update(target.provider, target.model, reason))
                live.usage = usage  # for a screen that opens meanwhile
            try:
                outcome = await consume(iterator)
                live.status, live.error, live.usage = outcome.status, outcome.error, outcome.usage
                return outcome
            except asyncio.CancelledError:
                live.status = "cancelled"
                raise
            finally:
                live.finished_at = now_ms()
                if self.manager is not None:
                    await asyncio.shield(asyncio.to_thread(workflow_output.append, settings.omni_data_dir, workflow_id, live.to_dict()))
                    self.manager.turns.get(workflow_id, {}).pop(live.id, None)
                emit("turn_finished", {key: value for key, value in live.to_dict().items() if key not in ("blocks", "prompt")})

        async def consume(iterator: AsyncIterator[dict[str, Any]]) -> TurnOutcome:
            it = iterator.__aiter__()
            try:
                while True:
                    if tracker is not None:
                        violation = tracker.check_elapsed()
                        if violation is not None:
                            raise BudgetExceededError(violation)
                        remaining = tracker.remaining_seconds()
                        if remaining is not None:
                            try:
                                update = await asyncio.wait_for(it.__anext__(), timeout=max(0.0, remaining))
                            except TimeoutError as exc:
                                v = tracker.check_elapsed() or BudgetTracker(effective, started_at=0.0).check_elapsed()
                                assert v is not None
                                raise BudgetExceededError(v) from exc
                        else:
                            update = await it.__anext__()
                    else:
                        update = await it.__anext__()

                    take(update)

                    if tracker is not None:
                        violation = tracker.observe_update(update, {**usage, "costUsd": sum(spent.values())})
                        if violation is not None:
                            raise BudgetExceededError(violation)
            except StopAsyncIteration:
                text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
                return TurnOutcome(status="complete", text=text, usage=usage, commands=commands_run(content, refused), proposal=proposal_from(proposals, content))
            except BudgetExceededError as exc:
                text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
                return TurnOutcome(status="error", text=text, usage=usage, error=exc.violation.to_error_dict())
            except ProviderError as exc:
                return TurnOutcome(status="error", usage=usage, error=exc.to_dict(), untouched=not content)
            except Exception as exc:
                log.exception("workflow turn failed")
                return TurnOutcome(status="error", usage=usage, error={"code": "internal", "message": str(exc)})
            finally:
                aclose = getattr(it, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception:
                        pass

        if agent is not None:
            async def ask_permission(request: PermissionRequest) -> Decision:
                if not works:
                    if proposed := proposed_text(request):
                        proposals.append(proposed)
                    # Plans and reviews only look: no approval level lets them change anything
                    reads = request.kind in policy.READING and not request.outside_project
                    verdict, reason = policy.decide(request, "ask", [], settings, cwd) if reads else ("deny", None)
                    if verdict != "allow":
                        verdict, reason = "deny", reason or "計画・レビューは読み取りだけです"
                elif mode == "verify" and request.kind in policy.EDITING:
                    verdict, reason = "deny", "実地確認ではファイルを変更しません"
                elif self.manager is not None:
                    verdict, reason = self.manager.decide(workflow_id, request, cwd)
                else:
                    verdict, reason = policy.decide(request, self.approval_mode, [], settings, cwd)
                    if verdict == "ask":
                        verdict, reason = "deny", "確認できる利用者がいません"
                automatic = verdict != "ask"
                if verdict == "ask":
                    decision = await self.manager.ask(workflow_id, str(metadata.get("node_id") or ""), request, cwd, place=project, task=metadata.get("task"))
                    automatic = decision.automatic
                else:
                    decision = Decision(verdict, message=reason, automatic=True)
                live.decisions.append({"kind": request.kind, "title": request.command or ", ".join(request.paths) or request.title,
                                       "outcome": decision.outcome, "automatic": automatic, "reason": decision.message})
                emit("turn_decisions", {"id": live.id, "decisions": list(live.decisions)})
                if decision.outcome == "deny":
                    refused.add(request.tool_call_id)
                    take({"sessionUpdate": "tool_call_update", "toolCallId": request.tool_call_id,
                          "note": f"拒否: {decision.message}" if decision.message else "拒否しました"})
                return decision

            turn = Turn(
                conversation_id=f"wf-{metadata.get('workflow_id', 'x')}",
                mode="code" if works else mode,
                cwd=cwd,
                model=agent_model,
                text=prompt,
                prompt=prompt,
                fresh_prompt=prompt,
                unseen=[],
                earlier=[],
                native_session=None,
                temporary=True,
                effort=target.effort,
                ask_permission=ask_permission,
                on_session=lambda _sid: None,
                read_files=reads,
            )
            return await recorded(agent.run(turn))

        provider = self.state.registry.get(target.provider)
        if provider is None:
            return TurnOutcome(
                status="error",
                error={"code": "unknown_provider", "message": f"実行元が見つかりません: {target.provider}"},
            )
        request = ChatRequest(
            model=target.model,
            messages=[{"role": "user", "content": prompt}],
            effort=target.effort,
            data_dir=settings.omni_data_dir,
            web_search=False,
        )
        return await recorded(provider.stream(request, None))

    async def _checkpoint(self, cwd: Any, workflow_id: str, live: LiveTurn, project: str) -> None:
        """Keeps what a copy holds before a turn that may change it. The turn goes on without one, too."""
        def save() -> bool:
            with self.state.sessions() as session:
                if session.get(AppSetting, WORKTREE_PREFIX + project) is None:
                    return False  # the user's own folder is not ours to turn back
            checkpoints.save(cwd, workflow_id, live.id, project, self.state.settings)
            return True

        try:
            live.meta["checkpoint"] = await asyncio.to_thread(save)
        except checkpoints.CheckpointError as exc:
            live.meta["checkpoint_error"] = str(exc)

    async def verify(
        self,
        *,
        project: str,
        contract: VerifyContract,
        cached_ok_hash: str | None,
    ) -> VerifyResult:
        return await run_verify(
            self.state.settings,
            project,
            contract,
            cached_ok_hash=cached_ok_hash,
        )

    def state_hash(self, project: str) -> str:
        return git_state_hash(project_path(self.state.settings.omni_projects_dir, project).resolve())

    async def baseline(self, project: str, workflow_id: str) -> dict[str, str]:
        """How a folder looks before the work, so that only what the graph changes is reviewed and committed."""
        settings = self.state.settings
        cwd = project_path(settings.omni_projects_dir, project).resolve()
        try:
            return {"base": await asyncio.to_thread(checkpoints.save, cwd, workflow_id, str(uuid.uuid4()), project, settings)}
        except checkpoints.CheckpointError as exc:
            is_git = await asyncio.to_thread((cwd / ".git").exists)
            return {"base_error": f"作業前の状態を記録できませんでした（{exc}）" if is_git else "Git で管理されていないプロジェクトです"}

    async def commit(self, project: str, base: str, message: str) -> dict[str, Any]:
        settings = self.state.settings
        denied = policy.denied_by_env(PermissionRequest("commit", "execute", "変更のコミット", command="git commit"), settings)
        if denied or not settings.omni_allow_shell:
            return {"error": f"権限の上限により実行できません: {denied or 'コマンドの実行が許可されていません'}"}
        try:
            async with self.state.worktree_lock:
                return await asyncio.to_thread(lambda: checkpoints.commit(ProjectFiles(settings, project), base, project, message, settings))
        except checkpoints.CheckpointError as exc:
            return {"error": str(exc)}
        except FileError as exc:
            return {"error": exc.message}

    async def git_diff_summary(self, project: str, *, max_chars: int = 8000, base: str | None = None) -> dict[str, Any]:
        """Everything a graph changed in a folder since `base`, committed or not. Without one (no Git, no first commit,
        a run from before there was one) what differs from the last commit, in a copy from the commit it was made at."""
        settings = self.state.settings
        cwd = project_path(settings.omni_projects_dir, project).resolve()
        if base:
            try:
                done = await asyncio.to_thread(checkpoints.changes, cwd, base, project, settings, max_chars=max_chars)
                diff = done.diff if len(done.diff) <= max_chars else done.diff[:max_chars] + "\n... (diff truncated)"
                return {"status": "\n".join(f"{kind} {path}" for kind, path in done.files), "files": [path for _kind, path in done.files], "diff": diff}
            except checkpoints.CheckpointError as exc:
                log.warning("comparing with the state before the work failed: %s", exc)

        def read_diff() -> dict[str, Any]:
            def run_git(*args: str) -> str | None:
                proc = subprocess.run(
                    ["git", "-C", str(cwd), *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=15,
                )
                return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else None

            with self.state.sessions() as session:
                row = session.get(AppSetting, WORKTREE_PREFIX + project)
                base = str(row.value["base"]) if row is not None else "HEAD"
            if run_git("rev-parse", "--verify", "--quiet", "--end-of-options", base + "^{commit}") is None:
                base = (run_git("hash-object", "-t", "tree", "/dev/null") or "").strip()  # no commit yet: all of it is new
            options = ("--relative", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames")
            fields = (run_git("diff", *options, "--name-status", "-z", base, "--") or "").split("\0")
            changed = list(zip(fields[1::2], fields[::2], strict=False))
            new = [path for path in (run_git("ls-files", "--others", "--exclude-standard", "-z") or "").split("\0") if path]
            status = "\n".join([*(f"{kind} {path}" for path, kind in changed), *(f"?? {path}" for path in new)])
            # Secrets are named, but what they hold goes to no model
            secret = [f":(exclude,literal){path}" for path, _kind in changed if policy.sensitive_path(path, cwd, settings)]
            diff = run_git("diff", *options, base, "--", ".", *secret) or ""
            # New files are not in the diff: a review has to see them too
            for path in project_context.files(cwd, settings, "--others"):
                if len(diff) > max_chars:
                    break
                content = project_context.text(cwd, path, settings)
                diff += f"\n新規ファイル: {path}\n" + (content if content is not None else "（内容は表示できません）") + "\n"
            if len(diff) > max_chars:
                diff = diff[:max_chars] + "\n... (diff truncated)"
            return {"status": status, "files": [path for path, _kind in changed] + new, "diff": diff}

        return await asyncio.to_thread(read_diff)

    async def read_text(self, project: str, path: str) -> str | None:
        settings = self.state.settings
        cwd = project_path(settings.omni_projects_dir, project).resolve()
        return await asyncio.to_thread(project_context.text, cwd, path, settings)

    async def verify_steps(self, project: str, files: list[str]) -> list[tuple[str, str]]:
        settings = self.state.settings
        cwd = project_path(settings.omni_projects_dir, project).resolve()
        return await asyncio.to_thread(project_context.verify_steps, cwd, files, settings)

    async def create_worktree(self, source_project: str, title: str) -> dict[str, Any]:
        from .api.worktrees import copy_notes

        settings = self.state.settings
        if not settings.omni_allow_project_create or not settings.omni_allow_shell:
            raise PermissionError("Worktree 作成にはフォルダ作成とコマンド実行の許可が必要です")
        reason = policy.denied_by_env(
            PermissionRequest("worktree", "execute", "作業フォルダの操作", command="git worktree add", outside_project=True),
            settings,
        )
        if reason:
            raise PermissionError(f"権限の上限により Worktree を作成できません: {reason}")

        async with self.state.worktree_lock:
            def create() -> dict[str, Any]:
                files = ProjectFiles(settings, source_project)
                if not files.changes()["is_git"]:
                    raise ValueError("Worktree は Git リポジトリで作成してください")
                base = files.git("rev-parse", "--verify", "--end-of-options", "HEAD^{commit}").decode().strip()
                suffix = uuid.uuid4().hex[:12]
                parent, _, leaf = check_name(source_project).rpartition("/")
                child = f"{parent + '/' if parent else ''}{leaf[:60]}-wf-{suffix}"
                branch = "omni/wf-" + suffix
                path = settings.omni_projects_dir / child
                configs = files.git("config", "--null", "--list", "--includes").split(b"\0")
                drivers = {
                    entry.split(b"\n", 1)[0].decode("utf-8", "replace").rsplit(".", 1)[0]
                    for entry in configs
                    if entry.startswith(b"filter.") and b"\n" in entry
                }
                overrides: list[str] = []
                for driver in drivers:
                    for suffix_, value in (("smudge", ""), ("process", ""), ("required", "false")):
                        overrides += ["-c", f"{driver}.{suffix_}={value}"]
                files.git(*overrides, "worktree", "add", "-b", branch, "--", str(path), base)
                try:
                    notes = copy_notes(files, ProjectFiles(settings, child))
                except FileError:
                    notes = {}
                now = now_ms()
                conv = Conversation(
                    id=str(uuid.uuid4()),
                    title=title.strip()[:200] or child,
                    mode="code",
                    project=child,
                    agent_sessions=[],
                    sort_key=float(now),
                    created_at=now,
                    updated_at=now,
                )
                record = {
                    "name": child,
                    "source": source_project,
                    "branch": branch,
                    "base": base,
                    "title": title.strip()[:100] or child,
                    "conversation_id": conv.id,
                    "path": str(path.resolve()),
                    "source_path": str(files.root),
                    "notes": notes,
                }
                with self.state.sessions.begin() as session:
                    session.add(conv)
                    session.add(AppSetting(key=WORKTREE_PREFIX + child, value=record))
                return {"project": child, "branch": branch, "path": str(path.resolve()), "conversation_id": conv.id}

            return await asyncio.to_thread(create)


@dataclass
class _LiveStream:
    events: list[tuple[int, str, dict[str, Any]]] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    complete: bool = False
    finished_at: float | None = None

    def emit(self, name: str, data: dict[str, Any]) -> None:
        self.events.append((len(self.events) + 1, name, data))
        self.changed.set()
        self.changed = asyncio.Event()

    def mark_complete(self) -> None:
        self.complete = True
        self.finished_at = time.monotonic()
        self.changed.set()
        self.changed = asyncio.Event()


class WorkflowManager:
    """Manages active graph tasks, SSE fan-out, checkpoints, and HITL resume."""

    def __init__(self, app_state: Any, runtime_factory: Any = None) -> None:
        self.state = app_state
        self.runtime_factory = runtime_factory
        self.tasks: dict[str, asyncio.Task] = {}
        self.streams: dict[str, _LiveStream] = {}
        self.turns: dict[str, dict[str, LiveTurn]] = {}
        self.pending: dict[str, PendingAsk] = {}
        self.configs: dict[str, dict[str, Any]] = {}  # of running workflows, as the user last set them
        self.restoring: set[str] = set()  # their copies are being turned back
        self.closing = False

    def emit(self, workflow_id: str, name: str, data: dict[str, Any]) -> None:
        stream = self.streams.get(workflow_id)
        if stream is not None:
            stream.emit(name, data)

    # --- Permissions: what the user chose for this run, which can change while it runs ---

    def decide(self, workflow_id: str, request: PermissionRequest, cwd: Any) -> tuple[str, str | None]:
        config = self.configs.get(workflow_id) or {}
        return policy.decide(request, config.get("approval_mode"), config.get("allow_rules") or [], self.state.settings, cwd)

    async def ask(self, workflow_id: str, node_id: str, request: PermissionRequest, cwd: Any,
                  *, place: str = "", task: int | None = None) -> Decision:
        config = self.configs.get(workflow_id) or {}
        request_id = str(uuid.uuid4())
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = PendingAsk(workflow_id, str(config.get("title") or ""), str(config.get("project") or ""),
                                              node_id, request, future, cwd, place, task)
        self.emit(workflow_id, "permission", {"request_id": request_id, "node_id": node_id})
        try:
            return await future
        finally:
            self.pending.pop(request_id, None)
            self.emit(workflow_id, "permission_resolved", {"request_id": request_id})

    def answer(self, workflow_id: str, request_id: str, decision: Decision) -> bool:
        asked = self.pending.get(request_id)
        if asked is None or asked.workflow_id != workflow_id or asked.future.done():
            return False
        rule = policy.rule_for(asked.request) if decision.outcome == "allow_always" else None
        asked.future.set_result(decision)
        if rule is not None:
            rules = list((self.configs.get(workflow_id) or {}).get("allow_rules") or [])
            if rule not in rules:
                self._configure(workflow_id, {"allow_rules": [*rules, rule]})
        return True

    def _configure(self, workflow_id: str, changes: dict[str, Any]) -> None:
        config = self.store().configure(workflow_id, changes)
        if config is None:
            raise KeyError(workflow_id)
        if workflow_id in self.configs:
            self.configs[workflow_id] = config
        # What waits for an answer may be allowed now
        for asked in list(self.pending.values()):
            if asked.workflow_id == workflow_id and not asked.future.done() and self.decide(workflow_id, asked.request, asked.cwd)[0] == "allow":
                asked.future.set_result(Decision("allow", automatic=True))

    def set_permissions(self, workflow_id: str, *, approval_mode: str | None, auto_approve: list[str] | None,
                        allow_rules: list[dict[str, Any]] | None = None) -> WorkflowSnapshot:
        """Applies from the next operation on, also to what is waiting right now."""
        changes: dict[str, Any] = {}
        if approval_mode is not None:
            changes["approval_mode"] = policy.clamp(approval_mode, self.state.settings)
        if auto_approve is not None:
            changes["auto_approve"] = auto_approve
        if allow_rules is not None:
            changes["allow_rules"] = allow_rules
        self._configure(workflow_id, changes)
        snap = self.get(workflow_id)
        assert snap is not None
        if snap.status == "waiting_approval" and (snap.pending_gate or {}).get("node_id") in (auto_approve or []):
            # The gate looks again whether it can pass by itself
            return self.resume(workflow_id)
        return snap

    def output(self, workflow_id: str) -> list[dict[str, Any]]:
        entries = workflow_output.read(self.state.settings.omni_data_dir, workflow_id)
        known = {entry.get("id") for entry in entries}
        return entries + [workflow_output.trimmed(turn.to_dict()) for turn in list(self.turns.get(workflow_id, {}).values()) if turn.id not in known]

    def store(self) -> SqlCheckpointStore:
        return SqlCheckpointStore(self.state.sessions)

    def _runtime_for(self, config: dict[str, Any]) -> Any:
        if self.runtime_factory is not None:
            return self.runtime_factory(self.state, config)
        return AppWorkflowRuntime(self.state, approval_mode=config.get("approval_mode"), manager=self)

    def list(self, *, project: str | None = None, limit: int = 50) -> list[WorkflowSnapshot]:
        return self.store().list(project=project, limit=limit)

    def get(self, workflow_id: str) -> WorkflowSnapshot | None:
        return self.store().load(workflow_id)

    def waiting_gates(self) -> list[WorkflowSnapshot]:
        with self.state.sessions() as session:
            rows = session.scalars(
                select(WorkflowRun)
                .where(WorkflowRun.status == "waiting_approval")
                .order_by(WorkflowRun.updated_at.desc())
            )
            store = self.store()
            return [store._to_snapshot(row) for row in rows]

    def create_and_start(
        self,
        *,
        kind: str,
        title: str,
        project: str,
        config: dict[str, Any],
        conversation_id: str | None = None,
    ) -> WorkflowSnapshot:
        self._forget_old_streams()
        # Validate preset kind early before creating a row.
        runtime = self._runtime_for(config)
        spec = build_preset_graph(
            kind,
            runtime,
            global_max_attempts=self.state.settings.omni_loop_max_attempts,
            max_parallel_ceiling=self.state.settings.omni_workflow_max_parallel,
        )
        self.check_folder(kind, project, config)
        wf_id = str(uuid.uuid4())
        initial_state: dict[str, Any] = {"project": project}
        if config.get("max_review_rounds") is not None:
            initial_state["max_review_rounds"] = int(config["max_review_rounds"])
        snap = self.store().create(
            WorkflowSnapshot(
                id=wf_id,
                kind=kind,
                title=title.strip()[:200] or kind,
                project=project,
                conversation_id=conversation_id,
                status="pending",
                current_node=spec.entry,
                step_seq=0,
                state=initial_state,
                config={**config, "project": project, "title": title.strip()[:200] or kind},
            )
        )
        self._launch(wf_id, resume_input=None)
        return self.get(wf_id) or snap

    def check_folder(self, kind: str, project: str, config: dict[str, Any], workflow_id: str | None = None) -> None:
        """Two graphs in one folder would review and commit each other's work: the later one has to wait."""
        def writes(kind: str, config: dict[str, Any]) -> bool:
            return kind != "research" and not config.get("use_worktree")

        if not writes(kind, config):
            return
        with self.state.sessions() as session:
            rows = session.scalars(select(WorkflowRun).where(
                WorkflowRun.project == project, WorkflowRun.status.in_(("pending", "running", "waiting_approval", "paused", "interrupted"))))
            others = [self.store()._to_snapshot(row) for row in rows if row.id != workflow_id]
        for other in others:
            # One that waits with nothing but a plan has not touched the folder yet
            if writes(other.kind, other.config) and (self.active(other.id) or other.state.get("work_project")):
                raise ValueError(f"このプロジェクトでは「{other.title}」が進行中です。終わるか停止してから進めてください")

    def resume(self, workflow_id: str, *, resume_input: dict[str, Any] | None = None) -> WorkflowSnapshot:
        snap = self.get(workflow_id)
        if snap is None:
            raise KeyError(workflow_id)
        active = self.tasks.get(workflow_id)
        if workflow_id in self.restoring or (active is not None and not active.done()):
            raise RuntimeError("workflow_already_running")
        if snap.status not in ("waiting_approval", "interrupted", "paused", "pending"):
            raise ValueError(f"再開できない状態です: {snap.status}")
        if (resume_input or {}).get("decision") != "reject":
            self.check_folder(snap.kind, snap.project, snap.config, workflow_id)
        # Transition persisted status before returning so HTTP callers and Inbox immediately observe `running`.
        snap.status = "running"
        snap.pending_gate = None
        snap.error = None
        self.store().save(snap)
        self._launch(workflow_id, resume_input=resume_input)
        return self.get(workflow_id) or snap

    def cancel(self, workflow_id: str) -> bool:
        task = self.tasks.get(workflow_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        snap = self.get(workflow_id)
        if snap is not None and snap.status in ("waiting_approval", "paused", "interrupted", "pending"):
            snap.status = "cancelled"
            snap.pending_gate = None
            self.store().save(snap)
            stream = self.streams.get(workflow_id)
            if stream is not None:
                stream.emit("status", {"status": "cancelled"})
                stream.mark_complete()
            return True
        return False

    def restored(self, workflow_id: str, project: str, checkpoint: str, undo: str, label: str) -> WorkflowSnapshot:
        """Remembers that a copy was turned back: what was checked before says nothing about it any more."""
        snap = self.get(workflow_id)
        if snap is None:
            raise KeyError(workflow_id)
        all_ = dict(snap.state.get("restored") or {})
        before = all_.get(project) or {}
        stale = bool(before.get("stale"))
        if checkpoint == before.get("id"):  # takes the last step back, or does it again
            all_[project] = {"id": undo, "at": now_ms(), "label": before.get("label", ""), "undone": not before.get("undone"),
                             "stale": bool(before.get("stale_before")), "stale_before": stale}
        else:
            all_[project] = {"id": undo, "at": now_ms(), "label": label, "undone": False, "stale": True, "stale_before": stale}
        snap.state["restored"] = all_
        self.store().save(snap)
        return self.get(workflow_id) or snap

    def active(self, workflow_id: str) -> bool:
        task = self.tasks.get(workflow_id)
        return task is not None and not task.done()

    def working(self) -> list[dict[str, Any]]:
        return [{"workflow_id": workflow_id, "title": config.get("title") or "", "project": config.get("project")}
                for workflow_id, config in list(self.configs.items()) if self.active(workflow_id)]

    def busy_in(self, *projects: str) -> bool:
        """Whether a graph is at work on one of these projects (its copies are made while it runs)."""
        return any(self.active(workflow_id) and config.get("project") in projects for workflow_id, config in list(self.configs.items()))

    def delete(self, workflow_id: str) -> None:
        """The run, its steps and its record. Changed files, copies and commits stay."""
        if self.active(workflow_id) or workflow_id in self.restoring:
            raise RuntimeError("workflow_already_running")
        with self.state.sessions.begin() as session:
            row = session.get(WorkflowRun, workflow_id)
            if row is None:
                raise KeyError(workflow_id)
            project = row.project
            session.delete(row)
        try:
            checkpoints.forget(project_path(self.state.settings.omni_projects_dir, project).resolve(), workflow_id)
        except (checkpoints.CheckpointError, ValueError, OSError):
            log.info("no checkpoints to remove for workflow %s", workflow_id)  # not a Git project, or it is gone
        workflow_output.delete(self.state.settings.omni_data_dir, workflow_id)
        self.tasks.pop(workflow_id, None)
        self.streams.pop(workflow_id, None)

    def _launch(self, workflow_id: str, *, resume_input: dict[str, Any] | None) -> None:
        stream = _LiveStream()
        self.streams[workflow_id] = stream

        async def runner_task() -> None:
            store = self.store()
            snap = store.load(workflow_id)
            if snap is None:
                stream.mark_complete()
                return
            self.configs[workflow_id] = snap.config
            runtime = self._runtime_for(snap.config)

            def on_event(name: str, data: dict[str, Any]) -> None:
                stream.emit(name, data)
                if name == "loop" and data.get("kind") == "verify_finished":
                    workflow_output.append(self.state.settings.omni_data_dir, workflow_id, {**data, "type": "check"})

            spec = build_preset_graph(
                snap.kind,
                runtime,
                global_max_attempts=self.state.settings.omni_loop_max_attempts,
                max_parallel_ceiling=self.state.settings.omni_workflow_max_parallel,
            )
            graph_runner = StateGraphRunner(store)
            try:
                final = await graph_runner.run(
                    spec,
                    workflow_id,
                    resume_input=resume_input,
                    on_event=on_event,
                )
                if final.status == "cancelled" and self.closing:
                    # The server stops, not the user: it can go on from this step later
                    final.status = "interrupted"
                    store.save(final)
                if final.status in ("complete", "failed"):
                    try:
                        await asyncio.to_thread(
                            shared_log.append,
                            self.state.settings.omni_data_dir,
                            kind="run",
                            project=final.project,
                            source=f"workflow:{final.kind}",
                            title=final.title,
                            summary=f"{final.status} ({len(final.steps)} ステップ)",
                            meta={"workflow_id": final.id, "status": final.status, "usage": final.usage},
                        )
                    except Exception:
                        log.exception("recording workflow shared log failed")
            finally:
                self.configs.pop(workflow_id, None)
                self.turns.pop(workflow_id, None)
                stream.mark_complete()

        self.tasks[workflow_id] = asyncio.create_task(runner_task())

    async def subscribe(self, workflow_id: str, after: int = 0) -> AsyncIterator[tuple[int, str, dict[str, Any]]]:
        stream = self.streams.get(workflow_id)
        if stream is None:
            snap = self.get(workflow_id)
            if snap is not None:
                yield (1, "status", {"status": snap.status, "pending_gate": snap.pending_gate, "error": snap.error})
            return
        sent = after if after <= len(stream.events) else 0  # a number from before the run was resumed
        while True:
            changed = stream.changed
            while sent < len(stream.events):
                sent += 1
                yield stream.events[sent - 1]
            if stream.complete:
                return
            await changed.wait()

    async def close_all(self) -> None:
        self.closing = True
        tasks = [task for task in self.tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _forget_old_streams(self) -> None:
        limit = time.monotonic() - KEEP_STREAMS_SECONDS
        for wf_id in [k for k, s in self.streams.items() if s.finished_at is not None and s.finished_at < limit]:
            self.streams.pop(wf_id, None)

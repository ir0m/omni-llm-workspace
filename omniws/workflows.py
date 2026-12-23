"""Application runtime wiring for durable workflows: SQLite checkpointer, runtime adapter, and manager."""

from __future__ import annotations

import asyncio
import copy
import logging
import subprocess
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from . import blocks, shared_log
from .agents import policy
from .agents.base import Decision, PermissionRequest, Turn
from .agents.opencode import FREE, PROVIDER_IDS
from .db import now_ms
from .engine.graph import StateGraphRunner, StepRecord, WorkflowSnapshot
from .engine.harness import BudgetExceededError, BudgetTracker, RunBudget, VerifyContract, VerifyResult, git_state_hash, run_verify
from .engine.loop import TurnOutcome
from .engine.presets import ModelTarget, build_preset_graph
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
            usage={k: int(v) for k, v in (row.usage or {}).items() if isinstance(v, (int, float))},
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


class AppWorkflowRuntime:
    """Connects pure graph presets to existing providers, agents, policy gates, scripts_runner, and worktrees."""

    def __init__(self, app_state: Any, *, approval_mode: str | None = None) -> None:
        self.state = app_state
        self.approval_mode = approval_mode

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
        settings = self.state.settings
        effective = (budget or RunBudget()).effective(settings.omni_run_max_seconds, settings.omni_run_max_tokens)
        tracker = BudgetTracker(effective) if effective.active() else None
        cwd = project_path(settings.omni_projects_dir, project).resolve()

        agent = self.state.agents.get(target.provider)
        agent_model = target.model
        if agent is None and mode == "code":
            # The same choice as in a conversation: OpenCode edits files for its free models and for API/local models
            opencode = self.state.agents.get("opencode")
            allowed = target.provider in PROVIDER_IDS or (target.provider == FREE and settings.omni_allow_opencode_free)
            if allowed and opencode and opencode.installed():
                agent = opencode
                agent_model = opencode.model_ref(target.provider, target.model)

        content: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}

        async def consume(iterator: AsyncIterator[dict[str, Any]]) -> TurnOutcome:
            nonlocal usage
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

                    if update.get("sessionUpdate") == "usage_update":
                        usage = blocks.merge_usage(usage, update)
                    else:
                        blocks.apply(content, update)

                    if tracker is not None:
                        violation = tracker.observe_update(update, usage)
                        if violation is not None:
                            raise BudgetExceededError(violation)
            except StopAsyncIteration:
                text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
                return TurnOutcome(status="complete", text=text, usage=usage)
            except BudgetExceededError as exc:
                text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
                return TurnOutcome(status="error", text=text, usage=usage, error=exc.violation.to_error_dict())
            except asyncio.CancelledError:
                return TurnOutcome(status="cancelled", usage=usage)
            except ProviderError as exc:
                return TurnOutcome(status="error", usage=usage, error=exc.to_dict())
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
            clamped_mode = policy.clamp(self.approval_mode, settings)
            rules: list[dict[str, Any]] = []

            async def ask_permission(request: PermissionRequest) -> Decision:
                verdict, reason = policy.decide(request, clamped_mode, rules, settings, cwd)
                if verdict == "allow":
                    return Decision("allow", automatic=True)
                msg = reason or "自律ワークフロー中は人間承認が必要な操作を自動許可できません"
                return Decision("deny", message=msg, automatic=True)

            turn = Turn(
                conversation_id=f"wf-{metadata.get('workflow_id', 'x')}",
                mode=mode,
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
            )
            return await consume(agent.run(turn))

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
        return await consume(provider.stream(request, None))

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

    async def git_diff_summary(self, project: str, *, max_chars: int = 8000) -> dict[str, Any]:
        cwd = project_path(self.state.settings.omni_projects_dir, project).resolve()

        def read_diff() -> dict[str, Any]:
            def run_git(*args: str) -> str:
                proc = subprocess.run(
                    ["git", "-C", str(cwd), *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=15,
                )
                return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else ""

            status = run_git("status", "--short").strip()
            files = [line[3:].strip() for line in status.splitlines() if len(line) > 3]
            diff = run_git("diff", "HEAD", "--no-ext-diff", "--no-textconv")
            if not diff:
                diff = run_git("diff", "--no-ext-diff", "--no-textconv")
            if len(diff) > max_chars:
                diff = diff[:max_chars] + "\n... (diff truncated)"
            return {"status": status, "files": files, "diff": diff}

        return await asyncio.to_thread(read_diff)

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

    def store(self) -> SqlCheckpointStore:
        return SqlCheckpointStore(self.state.sessions)

    def _runtime_for(self, config: dict[str, Any]) -> Any:
        if self.runtime_factory is not None:
            return self.runtime_factory(self.state, config)
        return AppWorkflowRuntime(self.state, approval_mode=config.get("approval_mode"))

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

    def resume(self, workflow_id: str, *, resume_input: dict[str, Any] | None = None) -> WorkflowSnapshot:
        snap = self.get(workflow_id)
        if snap is None:
            raise KeyError(workflow_id)
        active = self.tasks.get(workflow_id)
        if active is not None and not active.done():
            raise RuntimeError("workflow_already_running")
        if snap.status not in ("waiting_approval", "interrupted", "paused", "pending"):
            raise ValueError(f"再開できない状態です: {snap.status}")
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

    def _launch(self, workflow_id: str, *, resume_input: dict[str, Any] | None) -> None:
        stream = _LiveStream()
        self.streams[workflow_id] = stream

        async def runner_task() -> None:
            store = self.store()
            snap = store.load(workflow_id)
            if snap is None:
                stream.mark_complete()
                return
            runtime = self._runtime_for(snap.config)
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
                    on_event=lambda name, data: stream.emit(name, data),
                )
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
                stream.mark_complete()

        self.tasks[workflow_id] = asyncio.create_task(runner_task())

    async def subscribe(self, workflow_id: str, after: int = 0) -> AsyncIterator[tuple[int, str, dict[str, Any]]]:
        stream = self.streams.get(workflow_id)
        if stream is None:
            snap = self.get(workflow_id)
            if snap is not None:
                yield (1, "status", {"status": snap.status, "pending_gate": snap.pending_gate, "error": snap.error})
            return
        sent = after
        while True:
            changed = stream.changed
            while sent < len(stream.events):
                sent += 1
                yield stream.events[sent - 1]
            if stream.complete:
                return
            await changed.wait()

    async def close_all(self) -> None:
        tasks = [task for task in self.tasks.values() if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _forget_old_streams(self) -> None:
        limit = time.monotonic() - KEEP_STREAMS_SECONDS
        for wf_id in [k for k, s in self.streams.items() if s.finished_at is not None and s.finished_at < limit]:
            self.streams.pop(wf_id, None)

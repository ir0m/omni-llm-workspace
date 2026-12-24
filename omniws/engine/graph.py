"""Layer 3 (Graph): zero-dependency durable StateGraph with checkpointing, idempotency, and HITL gates."""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

END = "__end__"
TERMINAL_STATUSES = frozenset({"complete", "failed", "cancelled"})


def _now_ms() -> int:
    return int(time.time() * 1000)


def _merge_usage(total: dict[str, int] | None, delta: dict[str, Any] | None) -> dict[str, int]:
    merged = {k: int(v) for k, v in (total or {}).items() if isinstance(v, (int, float))}
    if not delta:
        return merged
    for key in ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "reasoningTokens"):
        raw = delta.get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            merged[key] = merged.get(key, 0) + int(raw)
    return merged


@dataclass(frozen=True)
class GateSpec:
    """Pause point that surfaces in Inbox and resumes the graph once the human answers."""

    node_id: str
    title: str
    prompt: str
    preview: str = ""
    options: tuple[str, ...] = ("approve", "revise", "reject")

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "title": self.title,
            "prompt": self.prompt,
            "preview": self.preview,
            "options": list(self.options),
        }


@dataclass(frozen=True)
class NodeResult:
    status: str = "ok"  # ok | wait_human | fail
    state_patch: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    gate: GateSpec | None = None
    error: dict[str, Any] | None = None

    def to_record(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "state_patch": copy.deepcopy(self.state_patch),
            "summary": self.summary,
            "usage": dict(self.usage),
            "gate": self.gate.to_dict() if self.gate else None,
            "error": dict(self.error) if self.error else None,
        }


@dataclass(frozen=True)
class StepRecord:
    step_seq: int
    node_id: str
    node_type: str
    idempotency_key: str
    status: str
    summary: str = ""
    result: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    started_at: int = field(default_factory=_now_ms)
    finished_at: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_seq": self.step_seq,
            "node_id": self.node_id,
            "node_type": self.node_type,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "summary": self.summary,
            "result": self.result,
            "usage": self.usage,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


@dataclass
class WorkflowSnapshot:
    id: str
    kind: str
    title: str
    project: str
    status: str = "pending"
    current_node: str | None = None
    step_seq: int = 0
    state: dict[str, Any] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    pending_gate: dict[str, Any] | None = None
    usage: dict[str, int] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    conversation_id: str | None = None
    created_at: int = field(default_factory=_now_ms)
    updated_at: int = field(default_factory=_now_ms)
    steps: list[StepRecord] = field(default_factory=list)

    def to_dict(self, *, include_steps: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "project": self.project,
            "conversation_id": self.conversation_id,
            "status": self.status,
            "current_node": self.current_node,
            "step_seq": self.step_seq,
            "state": self.state,
            "config": self.config,
            "pending_gate": self.pending_gate,
            "usage": self.usage,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if include_steps:
            data["steps"] = [step.to_dict() for step in self.steps]
        return data


EventCallback = Callable[[str, dict[str, Any]], Awaitable[None] | None]


@dataclass
class NodeContext:
    workflow_id: str
    step_seq: int
    node_id: str
    idempotency_key: str
    state: dict[str, Any]
    config: dict[str, Any]
    resume_input: dict[str, Any] | None = None
    _emit: EventCallback | None = None

    async def emit(self, name: str, data: dict[str, Any]) -> None:
        if self._emit is None:
            return
        maybe = self._emit(name, data)
        if asyncio.iscoroutine(maybe):
            await maybe


NodeFn = Callable[[NodeContext], Awaitable[NodeResult]]
EdgeFn = Callable[[dict[str, Any]], str]


@dataclass(frozen=True)
class NodeSpec:
    id: str
    node_type: str
    fn: NodeFn


@dataclass(frozen=True)
class GraphSpec:
    kind: str
    entry: str
    nodes: dict[str, NodeSpec]
    edges: dict[str, EdgeFn]
    max_steps: int = 40


class CheckpointStore(Protocol):
    def load(self, workflow_id: str) -> WorkflowSnapshot | None: ...
    def save(self, snapshot: WorkflowSnapshot) -> None: ...
    def find_step(self, idempotency_key: str) -> StepRecord | None: ...
    def upsert_step(self, workflow_id: str, record: StepRecord) -> None: ...


class MemoryCheckpointStore:
    """In-memory checkpointer for deterministic unit tests."""

    def __init__(self) -> None:
        self.snapshots: dict[str, WorkflowSnapshot] = {}
        self.steps_by_key: dict[str, StepRecord] = {}
        self.steps_by_workflow: dict[str, list[StepRecord]] = {}

    def load(self, workflow_id: str) -> WorkflowSnapshot | None:
        snap = self.snapshots.get(workflow_id)
        if snap is None:
            return None
        cloned = copy.deepcopy(snap)
        cloned.steps = copy.deepcopy(self.steps_by_workflow.get(workflow_id, []))
        return cloned

    def save(self, snapshot: WorkflowSnapshot) -> None:
        snapshot.updated_at = _now_ms()
        stored = copy.deepcopy(snapshot)
        stored.steps = []
        self.snapshots[snapshot.id] = stored

    def find_step(self, idempotency_key: str) -> StepRecord | None:
        found = self.steps_by_key.get(idempotency_key)
        return copy.deepcopy(found) if found is not None else None

    def upsert_step(self, workflow_id: str, record: StepRecord) -> None:
        stored = copy.deepcopy(record)
        self.steps_by_key[record.idempotency_key] = stored
        bucket = self.steps_by_workflow.setdefault(workflow_id, [])
        for idx, existing in enumerate(bucket):
            if existing.idempotency_key == record.idempotency_key:
                bucket[idx] = stored
                return
        bucket.append(stored)
        bucket.sort(key=lambda item: item.step_seq)


async def _send_event(callback: EventCallback | None, name: str, data: dict[str, Any]) -> None:
    if callback is None:
        return
    maybe = callback(name, data)
    if asyncio.iscoroutine(maybe):
        await maybe


def _apply_patch(state: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        state[key] = copy.deepcopy(value)


class StateGraphRunner:
    """Executes a `GraphSpec` step-by-step with durable checkpoints and idempotent side effects."""

    def __init__(self, store: CheckpointStore) -> None:
        self.store = store

    async def run(
        self,
        spec: GraphSpec,
        workflow_id: str,
        *,
        resume_input: dict[str, Any] | None = None,
        on_event: EventCallback | None = None,
    ) -> WorkflowSnapshot:
        snap = self.store.load(workflow_id)
        if snap is None:
            raise KeyError(f"workflow not found: {workflow_id}")
        if snap.status in TERMINAL_STATUSES:
            return snap

        pending_resume = copy.deepcopy(resume_input) if resume_input is not None else None
        if snap.current_node is None:
            snap.current_node = spec.entry
        snap.status = "running"
        snap.pending_gate = None
        snap.error = None
        self.store.save(snap)
        await _send_event(on_event, "status", {"status": "running", "current_node": snap.current_node, "step_seq": snap.step_seq})

        try:
            while snap.current_node is not None and snap.current_node != END:
                if snap.step_seq >= spec.max_steps:
                    snap.status = "failed"
                    snap.error = {
                        "code": "max_steps",
                        "message": f"グラフの最大ステップ数（{spec.max_steps}）を超過しました",
                    }
                    self.store.save(snap)
                    await _send_event(on_event, "status", {"status": "failed", "error": snap.error})
                    return self.store.load(workflow_id) or snap

                node = spec.nodes.get(snap.current_node)
                if node is None:
                    snap.status = "failed"
                    snap.error = {"code": "unknown_node", "message": f"未知のノードです: {snap.current_node}"}
                    self.store.save(snap)
                    await _send_event(on_event, "status", {"status": "failed", "error": snap.error})
                    return self.store.load(workflow_id) or snap

                idem_key = f"{workflow_id}:{snap.step_seq}:{node.id}"
                existing = self.store.find_step(idem_key)

                # Idempotent replay: if this exact step already succeeded before a crash, reuse its patch without
                # re-running side effects (worktree creation, external writes, or LLM calls).
                if existing is not None and existing.status == "ok" and isinstance(existing.result, dict):
                    _apply_patch(snap.state, existing.result.get("state_patch") or {})
                    edge_fn = spec.edges.get(node.id)
                    next_node = edge_fn(snap.state) if edge_fn else END
                    snap.step_seq += 1
                    snap.current_node = None if next_node == END else next_node
                    self.store.save(snap)
                    await _send_event(
                        on_event,
                        "step_replayed",
                        {"step_seq": existing.step_seq, "node_id": node.id, "next_node": next_node},
                    )
                    continue

                # The user may have changed the settings (such as automatic approval) meanwhile
                latest = self.store.load(workflow_id)
                if latest is not None:
                    snap.config = latest.config

                started_at = _now_ms()
                running_record = StepRecord(
                    step_seq=snap.step_seq,
                    node_id=node.id,
                    node_type=node.node_type,
                    idempotency_key=idem_key,
                    status="running",
                    started_at=started_at,
                )
                self.store.upsert_step(workflow_id, running_record)
                await _send_event(
                    on_event,
                    "step_started",
                    {"step_seq": snap.step_seq, "node_id": node.id, "node_type": node.node_type},
                )

                ctx = NodeContext(
                    workflow_id=workflow_id,
                    step_seq=snap.step_seq,
                    node_id=node.id,
                    idempotency_key=idem_key,
                    state=copy.deepcopy(snap.state),
                    config=copy.deepcopy(snap.config),
                    resume_input=pending_resume,
                    _emit=on_event,
                )
                pending_resume = None

                result = await node.fn(ctx)
                finished_at = _now_ms()
                snap.usage = _merge_usage(snap.usage, result.usage)

                if result.status == "wait_human":
                    gate_dict = result.gate.to_dict() if result.gate else {
                        "node_id": node.id,
                        "title": f"{node.id} の確認",
                        "prompt": "続行してよいか判断してください",
                        "preview": "",
                        "options": ["approve", "revise", "reject"],
                    }
                    _apply_patch(snap.state, result.state_patch)
                    step_rec = StepRecord(
                        step_seq=snap.step_seq,
                        node_id=node.id,
                        node_type=node.node_type,
                        idempotency_key=idem_key,
                        status="wait_human",
                        summary=result.summary or gate_dict["title"],
                        result=result.to_record(),
                        usage=dict(result.usage) if result.usage else None,
                        started_at=started_at,
                        finished_at=finished_at,
                    )
                    self.store.upsert_step(workflow_id, step_rec)
                    snap.status = "waiting_approval"
                    snap.pending_gate = gate_dict
                    self.store.save(snap)
                    await _send_event(on_event, "gate", {"step_seq": snap.step_seq, "gate": gate_dict})
                    await _send_event(on_event, "status", {"status": "waiting_approval", "pending_gate": gate_dict})
                    return self.store.load(workflow_id) or snap

                if result.status != "ok":
                    _apply_patch(snap.state, result.state_patch)
                    err = result.error or {"code": "node_failed", "message": result.summary or f"ノード {node.id} が失敗しました"}
                    step_rec = StepRecord(
                        step_seq=snap.step_seq,
                        node_id=node.id,
                        node_type=node.node_type,
                        idempotency_key=idem_key,
                        status="fail",
                        summary=result.summary or str(err.get("message") or ""),
                        result=result.to_record(),
                        usage=dict(result.usage) if result.usage else None,
                        started_at=started_at,
                        finished_at=finished_at,
                    )
                    self.store.upsert_step(workflow_id, step_rec)
                    snap.status = "failed"
                    snap.error = err
                    self.store.save(snap)
                    await _send_event(on_event, "step_finished", step_rec.to_dict())
                    await _send_event(on_event, "status", {"status": "failed", "error": err, "usage": snap.usage})
                    return self.store.load(workflow_id) or snap

                _apply_patch(snap.state, result.state_patch)
                step_rec = StepRecord(
                    step_seq=snap.step_seq,
                    node_id=node.id,
                    node_type=node.node_type,
                    idempotency_key=idem_key,
                    status="ok",
                    summary=result.summary,
                    result=result.to_record(),
                    usage=dict(result.usage) if result.usage else None,
                    started_at=started_at,
                    finished_at=finished_at,
                )
                self.store.upsert_step(workflow_id, step_rec)

                edge_fn = spec.edges.get(node.id)
                next_node = edge_fn(snap.state) if edge_fn else END
                snap.step_seq += 1
                snap.current_node = None if next_node == END else next_node
                self.store.save(snap)
                await _send_event(
                    on_event,
                    "step_finished",
                    {**step_rec.to_dict(), "next_node": next_node},
                )

            snap.status = "complete"
            snap.current_node = None
            snap.pending_gate = None
            self.store.save(snap)
            await _send_event(on_event, "status", {"status": "complete", "usage": snap.usage})
            return self.store.load(workflow_id) or snap

        except asyncio.CancelledError:
            snap.status = "cancelled"
            snap.pending_gate = None
            self.store.save(snap)
            await _send_event(on_event, "status", {"status": "cancelled", "usage": snap.usage})
            return self.store.load(workflow_id) or snap
        except Exception as exc:
            snap.status = "failed"
            snap.error = {"code": "internal", "message": f"{type(exc).__name__}: {exc}"}
            self.store.save(snap)
            await _send_event(on_event, "status", {"status": "failed", "error": snap.error, "usage": snap.usage})
            return self.store.load(workflow_id) or snap

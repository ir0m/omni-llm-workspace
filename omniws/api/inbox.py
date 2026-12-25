"""What is waiting for the user across all conversations: agents asking for approval, and agents
and graphs at work.

The AI sidebar reads this; it only looks at runs in memory, so it is cheap to poll.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from ..models import Conversation
from ..runs import RunManager

router = APIRouter(prefix="/api/inbox")
DIFF_PREVIEW = 2000
DIFF_FULL = 40_000  # decided from this list, not from a stream of the run


@router.get("")
async def inbox(request: Request):
    state = request.app.state
    runs: RunManager = state.runs
    active = [run for run in list(runs.runs.values()) if not run.done]
    ids = {run.conversation_id for run in active}

    def titles() -> dict[str, Conversation]:
        if not ids:
            return {}
        with state.sessions() as session:
            return {row.id: row for row in session.scalars(select(Conversation).where(Conversation.id.in_(ids)))}

    conversations = await run_in_threadpool(titles)
    approvals, working = [], []
    for run in active:
        conversation = conversations.get(run.conversation_id)
        if conversation is None:
            continue
        about = {"conversation_id": conversation.id, "conversation_title": conversation.title,
                 "project": conversation.project, "mode": conversation.mode, "run_id": run.id}
        pending = list(run.pending.items())
        for request_id, (asked, _future) in pending:
            approvals.append({**about, "request_id": request_id, "kind": asked.kind, "title": asked.title,
                              "command": asked.command, "paths": asked.paths[:5], "outside_project": asked.outside_project,
                              "diff": (asked.diff or "")[:DIFF_PREVIEW] or None, "plan": (asked.plan or "")[:DIFF_PREVIEW] or None})
        if not pending:
            working.append(about)

    workflows_mgr = getattr(state, "workflows", None)
    graphs = workflows_mgr.working() if workflows_mgr is not None else []
    if workflows_mgr is not None:
        for request_id, item in list(workflows_mgr.pending.items()):
            asked = item.request
            approvals.append({
                "conversation_id": "", "conversation_title": f"グラフ: {item.title}", "project": item.project, "mode": "code",
                "run_id": item.workflow_id, "request_id": request_id, "kind": asked.kind, "title": asked.title,
                "command": asked.command, "paths": asked.paths[:20], "outside_project": asked.outside_project,
                "diff": (asked.diff or "")[:DIFF_FULL] or None, "plan": asked.plan,
                "workflow_id": item.workflow_id, "node_id": item.node_id, "place": item.place or item.project, "task": item.task,
            })
        gates = await run_in_threadpool(workflows_mgr.waiting_gates)
        for wf in gates:
            gate = wf.pending_gate or {}
            approvals.append({
                "conversation_id": wf.conversation_id or "",
                "conversation_title": f"グラフ: {wf.title}",
                "project": wf.project,
                "mode": "code",
                "run_id": wf.id,
                "request_id": f"wf:{wf.id}:{wf.step_seq}",
                "kind": "workflow_gate",
                "title": str(gate.get("title") or wf.title),
                "command": None,
                "paths": [],
                "outside_project": False,
                "diff": None,
                "plan": str(gate.get("preview") or "")[:DIFF_PREVIEW] or None,
                "workflow_id": wf.id,
                "workflow_kind": wf.kind,
                "node_id": gate.get("node_id") or wf.current_node,
                "gate_prompt": str(gate.get("prompt") or ""),
                "gate_options": list(gate.get("options") or ["approve", "revise", "reject"]),
            })
    return {"approvals": approvals, "working": working, "graphs": graphs}

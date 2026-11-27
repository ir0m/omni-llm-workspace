"""What is waiting for the user across all conversations: agents asking for approval, and agents at work.

The Today screen reads this; it only looks at runs in memory, so it is cheap to poll.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from ..models import Conversation
from ..runs import RunManager

router = APIRouter(prefix="/api/inbox")
DIFF_PREVIEW = 2000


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
    return {"approvals": approvals, "working": working}

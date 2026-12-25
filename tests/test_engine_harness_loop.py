"""Tests for Layer 1 (Harness) and Layer 2 (Verify-Fix & Fresh-Context Checklist Loops)."""

from __future__ import annotations

import asyncio
import json
import stat
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from omniws.engine.harness import (
    BudgetTracker,
    RunBudget,
    VerifyContract,
    VerifyResult,
    add_usage,
    git_state_hash,
    run_verify,
    suggest_verify_contract,
)
from omniws.engine.loop import (
    ChecklistItem,
    ChecklistProgress,
    LoopBudget,
    TurnOutcome,
    run_checklist_loop,
    run_verify_fix_loop,
)
from omniws.events import message_chunk, usage_update
from omniws.main import create_app
from omniws.providers.registry import Registry
from omniws.runs import RunManager

from .conftest import PASSWORD, FakeProvider, make_settings, read_events


def _init_git_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    (root / ".gitignore").write_text("ignored.tmp\n", encoding="utf-8")
    (root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".gitignore", "app.py"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True)


# --- Layer 1: Harness ------------------------------------------------------------------------------------


def test_run_budget_effective_clamps_to_stricter_ceiling():
    budget = RunBudget(max_seconds=120, max_tokens=5000, max_consecutive_tool_errors=3)
    clamped = budget.effective(global_max_seconds=60, global_max_tokens=10000)
    assert clamped.max_seconds == 60.0
    assert clamped.max_tokens == 5000
    assert clamped.max_consecutive_tool_errors == 3

    only_global = RunBudget().effective(global_max_seconds=30, global_max_tokens=2000)
    assert only_global.max_seconds == 30.0
    assert only_global.max_tokens == 2000
    assert only_global.active() is True


def _tool_call(call_id: str, title: str, *, kind: str = "execute", status: str = "in_progress") -> dict:
    return {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title, "kind": kind, "status": status}


def _tool_call_update(call_id: str, *, status: str) -> dict:
    return {"sessionUpdate": "tool_call_update", "toolCallId": call_id, "status": status}


def test_budget_tracker_consecutive_tool_errors_and_tokens():
    tracker = BudgetTracker(RunBudget(max_tokens=100, max_consecutive_tool_errors=2), started_at=100.0)
    # First tool fails; duplicate event with same id must not double-count.
    assert tracker.observe_update(_tool_call_update("t1", status="failed"), now=101.0) is None
    assert tracker.observe_update(_tool_call_update("t1", status="failed"), now=101.5) is None
    assert tracker.consecutive_tool_errors == 1
    # A completed tool resets the consecutive counter.
    assert tracker.observe_update(_tool_call_update("t2", status="completed"), now=102.0) is None
    assert tracker.consecutive_tool_errors == 0
    # Two distinct failures trip the ceiling.
    assert tracker.observe_update(_tool_call_update("t3", status="failed"), now=103.0) is None
    violation = tracker.observe_update(_tool_call_update("t4", status="failed"), now=104.0)
    assert violation is not None and violation.reason == "max_consecutive_tool_errors"

    tok_tracker = BudgetTracker(RunBudget(max_tokens=50), started_at=100.0)
    assert tok_tracker.observe_update(usage_update(input_tokens=30, output_tokens=20), {"inputTokens": 30, "outputTokens": 20}, now=101.0) is None
    tok_violation = tok_tracker.observe_update(
        usage_update(input_tokens=30, output_tokens=21), {"inputTokens": 30, "outputTokens": 21}, now=102.0
    )
    assert tok_violation is not None and tok_violation.reason == "max_tokens"


def test_costs_are_added_up_and_limited():
    total: dict = {}
    for usage in ({"inputTokens": 5, "costUsd": 0.25, "contextWindow": 1000, "resolvedModel": "m"}, {"outputTokens": 2, "costUsd": 0.5, "costEstimated": True}, None, {}):
        add_usage(total, usage)
    assert total == {"inputTokens": 5, "outputTokens": 2, "costUsd": 0.75, "costEstimated": True}
    clamped = RunBudget(max_cost_usd=3).effective(global_max_cost_usd=0.5)
    assert clamped.max_cost_usd == 0.5 and clamped.active() and RunBudget.from_dict(clamped.to_dict()) == clamped
    assert RunBudget(max_cost_usd=0.2).effective(global_max_cost_usd=0.5).max_cost_usd == 0.2
    assert not RunBudget(max_cost_usd=0).effective().active()
    tracker = BudgetTracker(clamped)
    assert tracker.observe_update(usage_update(), {"costUsd": 0.5}) is None
    violation = tracker.observe_update(usage_update(), {"costUsd": 0.51})
    assert violation is not None and violation.reason == "max_cost_usd" and "$0.5" in violation.message
    assert tracker.check_cost(0.5, starting=True) is not None and tracker.check_cost(0.49, starting=True) is None


def test_git_state_hash_tracks_changes_and_ignores_gitignored(tmp_path):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    h0 = git_state_hash(repo)
    # Ignored file does not change the workspace hash.
    (repo / "ignored.tmp").write_text("noise\n", encoding="utf-8")
    assert git_state_hash(repo) == h0
    # Tracked modification changes the hash.
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    h1 = git_state_hash(repo)
    assert h1 != h0
    # Untracked non-ignored file changes the hash.
    (repo / "new.txt").write_text("hello\n", encoding="utf-8")
    h2 = git_state_hash(repo)
    assert h2 != h1

    # Non-git fallback hashes regular files deterministically.
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.txt").write_text("one", encoding="utf-8")
    p0 = git_state_hash(plain)
    (plain / "a.txt").write_text("two", encoding="utf-8")
    assert git_state_hash(plain) != p0


def test_suggest_verify_contract_precedence(tmp_path):
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert suggest_verify_contract(proj).command == "pytest -q"

    (proj / "Makefile").write_text("test:\n\tpytest\n", encoding="utf-8")
    assert suggest_verify_contract(proj).command == "make test"

    scripts_dir = proj / "scripts"
    scripts_dir.mkdir()
    check = scripts_dir / "check"
    check.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    check.chmod(check.stat().st_mode | stat.S_IXUSR)
    assert suggest_verify_contract(proj).command == "./scripts/check"


def test_run_verify_executes_and_uses_state_cache(tmp_path):
    settings = make_settings(tmp_path, omni_allow_terminal=True)
    proj = settings.omni_projects_dir / "demo"
    _init_git_repo(proj)
    contract = VerifyContract(command="python3 -B -c 'import app; assert app.VALUE == 2'", timeout=30)

    first = asyncio.run(run_verify(settings, "demo", contract, cwd=proj))
    assert first.ok is False
    assert first.exit_code != 0
    assert "AssertionError" in first.error_excerpt
    assert first.error_hash

    (proj / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    second = asyncio.run(run_verify(settings, "demo", contract, cwd=proj))
    assert second.ok is True
    assert second.skipped_cached is False
    assert second.state_hash != first.state_hash

    # Same workspace hash skips re-running the command.
    third = asyncio.run(run_verify(settings, "demo", contract, cwd=proj, cached_ok_hash=second.state_hash))
    assert third.ok is True
    assert third.skipped_cached is True
    assert third.duration == 0.0


def test_run_manager_enforces_token_time_and_tool_error_budgets():
    async def scenario():
        manager = RunManager()
        saved: list[tuple] = []

        def save(status, content, usage, error):
            saved.append((status, content, usage, error))

        # 1. Token budget exceeded
        async def token_stream(_run):
            yield message_chunk("途中まで")
            yield usage_update(input_tokens=20, output_tokens=15)
            yield message_chunk("これは届かない")

        r1 = manager.start("c1", "m1", token_stream, save, budget=RunBudget(max_tokens=30))
        await r1.task
        assert saved[-1][0] == "error"
        assert saved[-1][1] == [{"type": "text", "text": "途中まで"}]
        assert saved[-1][3]["code"] == "budget_exceeded"
        assert saved[-1][3]["reason"] == "max_tokens"

        # 2. Time budget exceeded while awaiting slow chunk
        async def slow_stream(_run):
            yield message_chunk("開始")
            await asyncio.sleep(0.5)
            yield message_chunk("遅い")

        r2 = manager.start("c2", "m2", slow_stream, save, budget=RunBudget(max_seconds=0.05))
        await r2.task
        assert saved[-1][0] == "error"
        assert saved[-1][3]["code"] == "budget_exceeded"
        assert saved[-1][3]["reason"] == "max_seconds"

        # 3. Consecutive tool errors exceeded
        async def tool_fail_stream(_run):
            yield _tool_call("a", "cmd1", kind="execute", status="in_progress")
            yield _tool_call_update("a", status="failed")
            yield _tool_call("b", "cmd2", kind="execute", status="in_progress")
            yield _tool_call_update("b", status="failed")
            yield message_chunk("never")

        r3 = manager.start("c3", "m3", tool_fail_stream, save, budget=RunBudget(max_consecutive_tool_errors=2))
        await r3.task
        assert saved[-1][0] == "error"
        assert saved[-1][3]["code"] == "budget_exceeded"
        assert saved[-1][3]["reason"] == "max_consecutive_tool_errors"

        # 4. Cost exceeded between two tool rounds
        async def costly_stream(_run):
            yield usage_update(input_tokens=1, cost_usd=0.3)
            yield message_chunk("never")

        r4 = manager.start("c4", "m4", costly_stream, save, budget=RunBudget(max_cost_usd=0.2))
        await r4.task
        assert saved[-1][0] == "error" and saved[-1][1] == [] and saved[-1][2]["costUsd"] == 0.3
        assert saved[-1][3]["reason"] == "max_cost_usd"

    asyncio.run(scenario())


def test_http_api_global_run_budget_and_verify_contract(tmp_path):
    settings = make_settings(tmp_path, omni_allow_terminal=True, omni_run_max_tokens=10)
    proj = settings.omni_projects_dir / "sample"
    _init_git_repo(proj)
    providers = {"fake": FakeProvider("fake", chunks=["hello"])}  # emits 10+5=15 tokens
    app = create_app(settings, web_dist=Path("/nonexistent"), registry=Registry(settings, providers), agents={})
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200

        # Global OMNI_RUN_MAX_TOKENS=10 stops a 15-token reply with budget_exceeded.
        conv_id = client.post("/api/conversations", json={}).json()["id"]
        started = client.post(f"/api/conversations/{conv_id}/messages",
                              json={"text": "hi", "provider": "fake", "model": "m1"}).json()
        events = read_events(client, started["run_id"])
        assert events[-1][2]["status"] == "error"
        assert events[-1][2]["error"]["code"] == "budget_exceeded"

        # Project verify contract CRUD + shell_deny protection.
        res = client.get("/api/projects/sample/verify-contract")
        assert res.status_code == 200
        assert res.json()["contract"] is None

        denied = client.put("/api/projects/sample/verify-contract", json={"command": "sudo pytest"})
        assert denied.status_code == 403

        put_res = client.put("/api/projects/sample/verify-contract",
                             json={"command": "python3 -c 'import app'", "timeout": 45, "rubric_path": "AGENTS.md"})
        assert put_res.status_code == 200
        assert put_res.json()["contract"] == {
            "command": "python3 -c 'import app'",
            "timeout": 45,
            "rubric_path": "AGENTS.md",
        }
        assert client.get("/api/projects/sample/verify-contract").json()["contract"]["command"] == "python3 -c 'import app'"

        cleared = client.put("/api/projects/sample/verify-contract", json={"command": ""})
        assert cleared.status_code == 200
        assert cleared.json()["contract"] is None


# --- Layer 2: Verify-Fix Loop & Fresh-Context Checklist Loop ---------------------------------------------


def test_verify_fix_loop_passes_on_second_attempt(tmp_path):
    settings = make_settings(tmp_path, omni_allow_terminal=True)
    proj = settings.omni_projects_dir / "fixme"
    _init_git_repo(proj)
    contract = VerifyContract(command="python3 -B -c 'import app; assert app.VALUE == 42'", timeout=30)

    prompts_seen: list[str] = []
    events_seen: list[str] = []

    async def fake_turn(prompt: str, fresh: bool, meta: dict) -> TurnOutcome:
        prompts_seen.append(prompt)
        if meta["attempt"] == 1:
            (proj / "app.py").write_text("VALUE = 7\n", encoding="utf-8")
            return TurnOutcome(status="complete", text="set 7", usage={"inputTokens": 100, "outputTokens": 20})
        assert "AssertionError" in prompt
        (proj / "app.py").write_text("VALUE = 42\n", encoding="utf-8")
        return TurnOutcome(status="complete", text="fixed to 42", usage={"inputTokens": 80, "outputTokens": 15})

    async def verify_fn(cached_hash: str | None) -> VerifyResult:
        return await run_verify(settings, "fixme", contract, cwd=proj, cached_ok_hash=cached_hash)

    result = asyncio.run(
        run_verify_fix_loop(
            "VALUE を 42 に変更してください",
            contract,
            fake_turn,
            verify_fn,
            cwd=proj,
            budget=LoopBudget(max_attempts=3),
            on_event=lambda ev: events_seen.append(ev.kind),
        )
    )
    assert result.ok is True
    assert result.status == "passed"
    assert len(result.attempts) == 2
    assert result.total_usage == {"inputTokens": 180, "outputTokens": 35}
    assert events_seen == [
        "attempt_started", "turn_finished", "verify_finished",
        "attempt_started", "turn_finished", "verify_finished",
        "loop_finished",
    ]


def test_verify_fix_loop_opens_circuit_when_no_file_changes(tmp_path):
    settings = make_settings(tmp_path, omni_allow_terminal=True)
    proj = settings.omni_projects_dir / "stagnant"
    _init_git_repo(proj)
    contract = VerifyContract(command="python3 -B -c 'import app; assert app.VALUE == 99'", timeout=30)
    verify_calls = 0

    async def lazy_turn(prompt: str, fresh: bool, meta: dict) -> TurnOutcome:
        # Never edits any file after attempt 1.
        return TurnOutcome(status="complete", text="nothing changed", usage={"inputTokens": 10, "outputTokens": 5})

    async def verify_fn(cached_hash: str | None) -> VerifyResult:
        nonlocal verify_calls
        verify_calls += 1
        return await run_verify(settings, "stagnant", contract, cwd=proj, cached_ok_hash=cached_hash)

    result = asyncio.run(
        run_verify_fix_loop(
            "直して",
            contract,
            lazy_turn,
            verify_fn,
            cwd=proj,
            budget=LoopBudget(max_attempts=4, max_stagnant_attempts=1),
        )
    )
    assert result.status == "circuit_open"
    assert len(result.attempts) == 2
    # Second attempt made zero edits, so verification was not wastefully re-executed.
    assert verify_calls == 1


def test_verify_fix_loop_respects_global_max_attempts_and_token_budget():
    contract = VerifyContract(command="pytest -q")
    counter = 0

    async def mutating_turn(prompt: str, fresh: bool, meta: dict) -> TurnOutcome:
        nonlocal counter
        counter += 1
        return TurnOutcome(status="complete", text=f"try {counter}", usage={"inputTokens": 40, "outputTokens": 20})

    async def always_fail(_cached: str | None) -> VerifyResult:
        return VerifyResult(
            ok=False, exit_code=1, timed_out=False, duration=0.1,
            output=f"err {counter}", error_excerpt=f"err {counter}",
            state_hash=f"state-{counter}", error_hash=f"errhash-{counter}",
        )

    # Clamped by global_max_attempts=2 even though LoopBudget asks for 10.
    exhausted = asyncio.run(
        run_verify_fix_loop(
            "task", contract, mutating_turn, always_fail,
            state_hash_fn=lambda: f"state-{counter}",
            budget=LoopBudget(max_attempts=10),
            global_max_attempts=2,
        )
    )
    assert exhausted.status == "exhausted"
    assert len(exhausted.attempts) == 2

    # Stops early on total token ceiling.
    counter = 0
    over_budget = asyncio.run(
        run_verify_fix_loop(
            "task", contract, mutating_turn, always_fail,
            state_hash_fn=lambda: f"state-{counter}",
            budget=LoopBudget(max_attempts=5, max_total_tokens=60),
        )
    )
    assert over_budget.status == "budget_exceeded"
    assert len(over_budget.attempts) == 1


def test_fresh_context_checklist_loop_persists_and_resumes(tmp_path):
    checkpoint_file = tmp_path / "progress.json"
    progress = ChecklistProgress(
        goal="機能Aを段階的に実装する",
        items=[
            ChecklistItem(id="t1", title="下準備", acceptance="t1 OK"),
            ChecklistItem(id="t2", title="本実装", acceptance="t2 OK"),
            ChecklistItem(id="t3", title="仕上げ", acceptance="t3 OK"),
        ],
        notes=["外部フレームワークは使わない"],
    )

    seen_calls: list[tuple[str, bool, str]] = []
    fail_t2_once = True

    def save_checkpoint(state: ChecklistProgress) -> None:
        checkpoint_file.write_text(json.dumps(state.to_dict(), ensure_ascii=False), encoding="utf-8")

    async def runner(prompt: str, fresh: bool, meta: dict) -> TurnOutcome:
        nonlocal fail_t2_once
        item_id = meta["checklist_item_id"]
        seen_calls.append((item_id, fresh, prompt))
        if item_id == "t2" and fail_t2_once:
            fail_t2_once = False
            return TurnOutcome(status="error", error={"code": "provider", "message": "一時失敗"})
        return TurnOutcome(status="complete", text=f"{item_id} を完了しました", usage={"inputTokens": 30, "outputTokens": 10})

    # First run completes t1 and fails on t2.
    first = asyncio.run(run_checklist_loop(progress, runner, on_checkpoint=save_checkpoint))
    assert first.status == "failed"
    assert first.completed_ids == ["t1"]
    assert first.failed_item_id == "t2"
    assert all(fresh for _, fresh, _ in seen_calls)

    # Reload external checkpoint file and resume; t1 is skipped and t2's prompt contains t1's summary.
    reloaded = ChecklistProgress.from_dict(json.loads(checkpoint_file.read_text(encoding="utf-8")))
    assert [i.id for i in reloaded.remaining()] == ["t2", "t3"]

    seen_calls.clear()
    second = asyncio.run(run_checklist_loop(reloaded, runner, on_checkpoint=save_checkpoint))
    assert second.ok is True
    assert second.completed_ids == ["t2", "t3"]
    assert [item_id for item_id, _, _ in seen_calls] == ["t2", "t3"]
    assert all(fresh for _, fresh, _ in seen_calls)
    assert "t1 を完了しました" in seen_calls[0][2]
    assert "外部フレームワークは使わない" in seen_calls[0][2]

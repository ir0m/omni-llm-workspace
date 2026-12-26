"""Tests for Layer 3 (StateGraph engine, presets, idempotency, durable resume, and Inbox gates)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from omniws.engine.graph import (
    END,
    GraphSpec,
    MemoryCheckpointStore,
    NodeContext,
    NodeResult,
    NodeSpec,
    StateGraphRunner,
    StepRecord,
    WorkflowSnapshot,
)
from omniws.engine.harness import RunBudget, VerifyContract, VerifyResult
from omniws.engine.loop import TurnOutcome
from omniws.engine.presets import CRITERIA, PRESET_CATALOG, ModelTarget, build_preset_graph, commit_message, merge_reviews, parse_evaluator_verdict, parse_trial, verdict_text
from omniws.main import create_app
from omniws.models import WorkflowRun
from omniws.workflows import AppWorkflowRuntime, SqlCheckpointStore
from omniws.providers.registry import Registry

from .conftest import PASSWORD, FakeProvider, make_settings


def _init_git_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    (root / "app.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "app.py"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True)


def _wait_workflow(client: TestClient, wf_id: str, statuses: set[str], timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        data = client.get(f"/api/workflows/{wf_id}").json()
        if data["status"] in statuses or time.monotonic() > deadline:
            return data
        time.sleep(0.03)


# --- Pure StateGraph unit tests --------------------------------------------------------------------------


def test_state_graph_idempotent_replay_and_max_steps():
    store = MemoryCheckpointStore()
    side_effect_calls = 0

    async def step_a(ctx: NodeContext) -> NodeResult:
        nonlocal side_effect_calls
        side_effect_calls += 1
        return NodeResult(status="ok", state_patch={"a": "done"}, summary="A ran")

    async def step_b(ctx: NodeContext) -> NodeResult:
        return NodeResult(status="ok", state_patch={"b": ctx.state["a"] + "+b"}, summary="B ran")

    spec = GraphSpec(
        kind="demo",
        entry="a",
        nodes={"a": NodeSpec("a", "script", step_a), "b": NodeSpec("b", "script", step_b)},
        edges={"a": lambda _s: "b", "b": lambda _s: END},
    )

    # Simulate a crash right after step `a` persisted its completed StepRecord, before snapshot moved to `b`.
    store.save(WorkflowSnapshot(id="wf-1", kind="demo", title="t", project="p", status="interrupted", current_node="a", step_seq=0))
    store.upsert_step(
        "wf-1",
        StepRecord(
            step_seq=0,
            node_id="a",
            node_type="script",
            idempotency_key="wf-1:0:a",
            status="ok",
            summary="A already ran",
            result=NodeResult(status="ok", state_patch={"a": "from-checkpoint"}, summary="A already ran").to_record(),
        ),
    )

    events: list[str] = []
    final = asyncio.run(StateGraphRunner(store).run(spec, "wf-1", on_event=lambda name, _d: events.append(name)))
    assert final.status == "complete"
    assert side_effect_calls == 0  # Side effect was replayed idempotently, never re-executed.
    assert final.state["b"] == "from-checkpoint+b"
    assert "step_replayed" in events

    # Max steps guard prevents infinite loops.
    loop_spec = GraphSpec(
        kind="loop",
        entry="spin",
        nodes={"spin": NodeSpec("spin", "script", lambda _c: _async_ok())},
        edges={"spin": lambda _s: "spin"},
        max_steps=3,
    )
    store.save(WorkflowSnapshot(id="wf-loop", kind="loop", title="l", project="p", current_node="spin", step_seq=0))
    stopped = asyncio.run(StateGraphRunner(store).run(loop_spec, "wf-loop"))
    assert stopped.status == "failed"
    assert stopped.error["code"] == "max_steps"


async def _async_ok() -> NodeResult:
    return NodeResult(status="ok")


def test_parse_evaluator_verdict_handles_json_and_fallback():
    parsed = parse_evaluator_verdict('レビュー結果:\n```json\n{"verdict": "revise", "summary": "境界値漏れ", "issues": ["空配列を確認"]}\n```')
    assert parsed == {"verdict": "revise", "summary": "境界値漏れ", "issues": ["空配列を確認"]}
    assert parse_evaluator_verdict("問題ありません")["verdict"] == "pass"
    assert parse_evaluator_verdict("要修正: 例外処理が不足")["verdict"] == "revise"
    # A review without a readable verdict is never shown as passed
    assert verdict_text(parse_evaluator_verdict("こんにちは")) == "合否を読み取れませんでした"
    assert verdict_text({"verdict": "pass"}) == "合格" and verdict_text(parsed) == "要修正"


def _reply(**verdicts: str) -> str:
    return json.dumps({"criteria": [{"id": key, "verdict": value, "evidence": f"{key}.py:1"} for key, value in verdicts.items()], "summary": "要約", "issues": []})


def test_the_verdict_follows_from_the_criteria():
    wanted = ("goal", "correct", "safe")
    good = parse_evaluator_verdict(_reply(goal="pass", correct="pass", safe="pass"), wanted)
    assert good["verdict"] == "pass" and "unclear" not in good
    # One failure is enough, whatever the model says about the whole
    bad = parse_evaluator_verdict(_reply(goal="pass", correct="pass", safe="revise").replace('"summary"', '"verdict": "pass", "summary"'), wanted)
    assert bad["verdict"] == "revise" and bad["issues"] == ["safe.py:1"]
    # A criterion that is left out or answered otherwise was not judged
    for reply in (_reply(goal="pass", correct="pass"), _reply(goal="pass", correct="pass", safe="maybe")):
        unsure = parse_evaluator_verdict(reply, wanted)
        assert verdict_text(unsure) == "確認できない基準があります" and unsure["criteria"][2]["verdict"] == "unclear"
    merged = merge_reviews([("正しさ", good), ("安全性", parse_evaluator_verdict("こんにちは", ("safe",)))])
    assert merged["verdict"] == "pass" and merged["unclear"] and "正しさ: 要約" in merged["summary"]
    merged = merge_reviews([("正しさ", good), ("安全性", bad), ("テスト", parse_evaluator_verdict("こんにちは"))])
    assert merged["verdict"] == "revise" and merged["issues"] == ["安全性: safe.py:1"] and "unclear" not in merged


# --- Preset graph tests with fake runtime ----------------------------------------------------------------


class _FakeRuntime:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.worktrees_created: list[str] = []
        self.commits: list[tuple[str, str, str]] = []
        self.active_parallel = 0
        self.peak_parallel = 0
        self.eval_round = 0
        self.verify_attempt = 0
        self.texts: dict[str, str] | None = None

    async def read_text(self, project: str, path: str) -> str | None:
        return f"{project}:{path}" if self.texts is None else self.texts.get(path)

    async def verify_steps(self, project: str, files: list[str]) -> list[tuple[str, str]]:
        return [(f"{project}/SKILL.md", "起動して試す")]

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
        node = metadata.get("node_id")
        self.calls.append({"project": project, "provider": target.provider, "model": target.model, "node": node, "fresh": fresh_session, "prompt": prompt})
        if node == "planner":
            return TurnOutcome(status="complete", text="## 計画\n1. 実装\n2. テスト", usage={"inputTokens": 20, "outputTokens": 10})
        if node == "evaluator":
            self.eval_round += 1
            if self.eval_round == 1:
                return TurnOutcome(
                    status="complete",
                    text='{"verdict": "revise", "summary": "エラー処理追加", "issues": ["ゼロ除算チェック"]}',
                    usage={"inputTokens": 30, "outputTokens": 12},
                )
            return TurnOutcome(
                status="complete",
                text='{"verdict": "pass", "summary": "LGTM", "issues": []}',
                usage={"inputTokens": 25, "outputTokens": 8},
            )
        if node == "fanout":
            self.active_parallel += 1
            self.peak_parallel = max(self.peak_parallel, self.active_parallel)
            await asyncio.sleep(0.03)
            self.active_parallel -= 1
            return TurnOutcome(status="complete", text=f"done {project}", usage={"inputTokens": 10, "outputTokens": 5})
        return TurnOutcome(status="complete", text="implemented", usage={"inputTokens": 40, "outputTokens": 20})

    async def verify(self, *, project: str, contract: VerifyContract, cached_ok_hash: str | None) -> VerifyResult:
        self.verify_attempt += 1
        return VerifyResult(ok=True, exit_code=0, timed_out=False, duration=0.05, output="ok", error_excerpt="", state_hash=f"h-{self.verify_attempt}", error_hash="")

    def state_hash(self, project: str) -> str:
        return f"s-{len(self.calls)}"

    async def baseline(self, project: str, workflow_id: str) -> dict[str, str]:
        return {"base": f"before-{project}"}

    async def commit(self, project: str, base: str, message: str) -> dict[str, Any]:
        self.commits.append((project, base, message))
        return {"commit": "abc1234", "subject": message.splitlines()[0], "files": 1, "skipped": [], "already": 0}

    async def git_diff_summary(self, project: str, *, max_chars: int = 8000, base: str | None = None) -> dict[str, Any]:
        assert base == f"before-{project}"
        files = ["shared.py", f"{project}.py"]
        return {"status": "\n".join(f" M {f}" for f in files), "files": files, "diff": "+pass\n"}

    async def create_worktree(self, source_project: str, title: str) -> dict[str, Any]:
        idx = len(self.worktrees_created) + 1
        name = f"{source_project}-wt-{idx}"
        self.worktrees_created.append(name)
        return {"project": name, "branch": f"omni/wf-{idx}"}


def test_plan_code_review_cross_model_revision_and_gates():
    store = MemoryCheckpointStore()
    runtime = _FakeRuntime()
    spec = build_preset_graph("plan-code-review", runtime)
    store.save(
        WorkflowSnapshot(
            id="wf-pcr",
            kind="plan-code-review",
            title="機能追加",
            project="app",
            current_node=spec.entry,
            state={"project": "app", "max_review_rounds": 2},
            config={
                "project": "app",
                "title": "機能追加",
                "goal": "安全な割り算を追加",
                "coder": {"provider": "claude_code", "model": "opus"},
                "planner": {"provider": "claude_code", "model": "opus"},
                "evaluator": {"provider": "codex", "model": "gpt"},
                "verify_command": "pytest -q",
                "use_worktree": True,
            },
        )
    )
    runner = StateGraphRunner(store)

    # 1. Planner runs and stops at plan_gate.
    s1 = asyncio.run(runner.run(spec, "wf-pcr"))
    assert s1.status == "waiting_approval"
    assert s1.pending_gate["node_id"] == "plan_gate"

    # 2. Human requests revision -> planner re-runs with feedback and pauses at plan_gate again.
    s2 = asyncio.run(runner.run(spec, "wf-pcr", resume_input={"decision": "revise", "comment": "テスト方針も書いて"}))
    assert s2.status == "waiting_approval"
    assert "テスト方針も書いて" in runtime.calls[-1]["prompt"]

    # 3. Human approves -> worktree -> coder -> evaluator(codex: revise) -> coder -> evaluator(codex: pass) -> finish_gate.
    s3 = asyncio.run(runner.run(spec, "wf-pcr", resume_input={"decision": "approve", "comment": ""}))
    assert s3.status == "waiting_approval"
    assert s3.pending_gate["node_id"] == "finish_gate"
    assert runtime.worktrees_created == ["app-wt-1"]
    eval_calls = [c for c in runtime.calls if c["node"] == "evaluator"]
    assert len(eval_calls) == 2
    assert all(c["provider"] == "codex" and c["fresh"] is True for c in eval_calls)
    coder_calls = [c for c in runtime.calls if c["node"] == "coder"]
    assert len(coder_calls) == 2
    assert "ゼロ除算チェック" in coder_calls[1]["prompt"]

    # 4. Human approves final gate -> complete.
    s4 = asyncio.run(runner.run(spec, "wf-pcr", resume_input={"decision": "approve", "comment": ""}))
    assert s4.status == "complete"
    assert runtime.commits == []  # a run from before graphs committed
    assert s4.usage["inputTokens"] > 0


def _review_run(runtime, **config):
    """A run whose plan is approved by itself, up to where it stops."""
    store = MemoryCheckpointStore()
    spec = build_preset_graph("plan-code-review", runtime, max_parallel_ceiling=2)
    model = {"provider": "fake", "model": "m1"}
    store.save(WorkflowSnapshot(id="wf", kind="plan-code-review", title="t", project="app", current_node=spec.entry, state={"project": "app"},
                                config={"project": "app", "goal": "g", "coder": model, "auto_approve": ["plan_gate", "finish_gate"], "use_worktree": True, **config}))
    return asyncio.run(StateGraphRunner(store).run(spec, "wf"))


class _Reviewers(_FakeRuntime):
    async def run_turn(self, **values) -> TurnOutcome:
        if values["metadata"]["node_id"] != "evaluator":
            return await super().run_turn(**values)
        self.calls.append({"node": "evaluator", "prompt": values["prompt"], "part": values["metadata"]["part"]})
        self.active_parallel += 1
        self.peak_parallel = max(self.peak_parallel, self.active_parallel)
        await asyncio.sleep(0.02)
        self.active_parallel -= 1
        wanted = [name for name in (*CRITERIA, "rubric") if f"\n- {name}: " in values["prompt"]]
        return TurnOutcome(status="complete", text=_reply(**dict.fromkeys(wanted, "pass")), usage={"inputTokens": 5})


def test_reviews_by_viewpoint_run_together_within_the_limit_and_use_the_project_rubric():
    runtime = _Reviewers()
    done = _review_run(runtime, review_parts=True, rubric_path="docs/REVIEW.md")
    calls = [call for call in runtime.calls if call["node"] == "evaluator"]
    assert done.status == "complete" and [call["part"] for call in calls] == ["正しさ", "安全性", "テスト"] and runtime.peak_parallel == 2
    assert [item["id"] for item in done.state["evaluation"]["criteria"]] == ["goal", "correct", "rubric", "safe", "tests"]
    assert "app:docs/REVIEW.md" in calls[0]["prompt"] and "app:docs/REVIEW.md" not in calls[1]["prompt"]  # the source, not the copy
    assert next(step for step in done.steps if step.node_id == "evaluator").usage["inputTokens"] == 15

    runtime = _Reviewers()
    runtime.texts = {}
    stopped = _review_run(runtime, rubric_path="docs/gone.md")
    assert stopped.pending_gate["node_id"] == "finish_gate" and stopped.state["evaluation"]["unclear"]


class _Trier(_Reviewers):
    """Tries the work out: each reply is (text, commands that ran, whether files changed meanwhile)."""

    def __init__(self, *replies) -> None:
        super().__init__()
        self.replies = list(replies)
        self.state = 0

    def state_hash(self, project: str) -> str:
        return f"s-{self.state}"

    async def run_turn(self, **values) -> TurnOutcome:
        if values["metadata"]["node_id"] != "verifier":
            return await super().run_turn(**values)
        self.calls.append({"node": "verifier", "prompt": values["prompt"], "mode": values["mode"]})
        text, commands, changed = self.replies.pop(0)
        self.state += changed
        return TurnOutcome(status="complete" if text else "error", text=text, commands=commands, error=None if text else {"code": "x", "message": "上限です"})


GOOD = '{"verdict": "pass", "summary": "動いた", "tried": [{"what": "空の入力", "result": "エラー表示", "ok": true}], "issues": []}'
BAD = '{"verdict": "revise", "summary": "落ちる", "tried": [{"what": "空の入力", "result": "500", "ok": false}], "issues": ["空の入力で500"]}'
VERIFIER = {"verifier": {"provider": "other", "model": "m2"}}


def test_a_failed_trial_goes_back_to_the_author_and_a_good_one_on_to_the_review():
    runtime = _Trier((BAD, ["run"], False), (GOOD, ["run"], False))
    done = _review_run(runtime, **VERIFIER)
    assert done.status == "complete" and [call["node"] for call in runtime.calls] == ["planner", "coder", "verifier", "coder", "verifier", "evaluator"]
    assert "# 実地確認で見つかった問題\n- 空の入力で500" in runtime.calls[3]["prompt"]
    tried = runtime.calls[2]
    assert tried["mode"] == "verify" and "app/SKILL.md" in tried["prompt"] and "起動して試す" in tried["prompt"]
    assert "空の入力: エラー表示" in runtime.calls[-1]["prompt"]


def test_a_trial_that_keeps_failing_ends_at_the_user():
    runtime = _Trier(*[(BAD, ["run"], False)] * 2)
    stopped = _review_run(runtime, **VERIFIER)
    assert [call["node"] for call in runtime.calls].count("verifier") == 2
    assert stopped.pending_gate["node_id"] == "finish_gate" and "実地確認で問題" in stopped.pending_gate["prompt"] and "落ちる" in stopped.pending_gate["preview"]


@pytest.mark.parametrize(("reply", "reason"), [
    ((GOOD, [], False), "1つも実行していません"),
    ((GOOD, ["run"], True), "ファイルが変わりました"),
    (("動きました", ["run"], False), "読み取れません"),
    (('{"verdict": "unclear", "summary": "許可がない"}', ["run"], False), "確かめられません"),
    (("", ["run"], False), "上限です"),
])
def test_a_pass_needs_proof(reply, reason):
    stopped = _review_run(_Trier(reply), **VERIFIER)
    assert stopped.status == "waiting_approval" and stopped.state["trial"]["verdict"] == "unclear"
    assert reason in stopped.pending_gate["prompt"]


def test_a_pass_with_something_broken_is_none():
    assert parse_trial(GOOD.replace("true", "false"), ["run"], "")["verdict"] == "revise"
    assert parse_trial('{"verdict": "pass", "tried": "x", "issues": null}', ["run"], "")["verdict"] == "pass"


class _Researchers(_FakeRuntime):
    def __init__(self, *splits: str, broken: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.splits, self.broken = list(splits), broken

    async def run_turn(self, **values) -> TurnOutcome:
        node, part = values["metadata"]["node_id"], values["metadata"].get("part")
        self.calls.append({"node": node, "part": part, "prompt": values["prompt"], "mode": values["mode"], "model": values["target"].model})
        if node == "split":
            return TurnOutcome(status="complete", text=self.splits.pop(0), usage={"inputTokens": 1})
        if node == "synthesis":
            return TurnOutcome(status="complete", text="# 報告", usage={"inputTokens": 1})
        self.active_parallel += 1
        self.peak_parallel = max(self.peak_parallel, self.active_parallel)
        await asyncio.sleep(0.02)
        self.active_parallel -= 1
        if part in self.broken:
            return TurnOutcome(status="error", error={"code": "x", "message": "上限です"})
        return TurnOutcome(status="complete", text=f"{part} の要点", usage={"inputTokens": 1})


ANGLES = json.dumps({"angles": [{"title": f"項目{n}", "question": f"問い{n}"} for n in range(1, 8)]})


def _research(runtime):
    store = MemoryCheckpointStore()
    spec = build_preset_graph("research", runtime, max_parallel_ceiling=2)
    store.save(WorkflowSnapshot(id="wf", kind="research", title="t", project="app", current_node=spec.entry, state={"project": "app"},
                                config={"project": "app", "goal": "全体", "coder": {"provider": "f", "model": "worker"}, "planner": {"provider": "f", "model": "lead"}}))
    return asyncio.run(StateGraphRunner(store).run(spec, "wf"))


def test_research_is_split_done_in_parallel_and_put_together():
    runtime = _Researchers("分けられません", ANGLES, broken=("2. 項目2",))
    done = _research(runtime)
    assert done.status == "complete" and done.state["report"] == "# 報告"
    assert [call["node"] for call in runtime.calls] == ["split"] * 2 + ["research"] * 5 + ["synthesis"]  # five at most
    assert runtime.peak_parallel == 2 and {call["mode"] for call in runtime.calls} == {"chat"}
    assert [call["model"] for call in runtime.calls[1:4]] == ["lead", "worker", "worker"] and runtime.calls[-1]["model"] == "lead"
    assert "1. 項目1 の要点" in runtime.calls[-1]["prompt"] and "# 調べられなかった項目（報告にも明記すること）\n- 項目2" in runtime.calls[-1]["prompt"]
    assert done.usage["inputTokens"] == 7


def test_research_without_a_split_or_any_result_fails():
    assert _research(_Researchers("?", '{"angles": "x"}')).error["code"] == "split_unreadable"
    failed = _research(_Researchers('{"angles": [{"title": "A"}]}', broken=("1. A",)))
    assert failed.status == "failed" and "上限です" in failed.error["message"]


class _Priced(_FakeRuntime):
    """Every turn costs 0.125 and says which model did it."""

    async def run_turn(self, **values) -> TurnOutcome:
        outcome = await super().run_turn(**values)
        about = values["metadata"]
        self.calls[-1].update(exclude=about.get("exclude_models"), escalate=about.get("escalate"))
        written = sum(1 for call in self.calls if call["node"] == "coder")
        return replace(outcome, usage={**outcome.usage, "costUsd": 0.125, "costEstimated": True, "contextWindow": 1000,
                                       "resolvedProvider": "x", "resolvedModel": f"model-{written}"})


def test_costs_add_up_and_the_checks_know_who_wrote_the_work():
    runtime = _Priced()
    done = _review_run(runtime, evaluator={"provider": "router", "model": "balanced"})
    calls = {node: [call for call in runtime.calls if call["node"] == node] for node in ("planner", "coder", "evaluator")}
    assert done.status == "complete" and [len(items) for items in calls.values()] == [1, 2, 2]
    assert done.usage["costUsd"] == 0.625 and done.usage["costEstimated"] is True and "contextWindow" not in done.usage
    assert [call["escalate"] for call in calls["coder"]] == [False, True]  # the review sent it back
    assert calls["evaluator"][0]["exclude"] == [{"provider": "x", "model": "model-1"}]
    assert calls["evaluator"][1]["exclude"] == [{"provider": "x", "model": "model-1"}, {"provider": "x", "model": "model-2"}]


def test_costs_survive_the_database(tmp_path):
    with TestClient(create_app(make_settings(tmp_path), web_dist=Path("/nonexistent"), agents={})) as client:
        store = SqlCheckpointStore(client.app.state.sessions)
        store.create(WorkflowSnapshot(id="wf", kind="research", title="t", project="p", usage={"inputTokens": 3, "costUsd": 0.0125, "costEstimated": True}))
        assert store.load("wf").usage == {"inputTokens": 3, "costUsd": 0.0125, "costEstimated": True}


def test_parallel_fanout_respects_concurrency_limit_and_detects_overlaps():
    store = MemoryCheckpointStore()
    runtime = _FakeRuntime()
    spec = build_preset_graph("parallel-fanout", runtime, max_parallel_ceiling=2)
    store.save(
        WorkflowSnapshot(
            id="wf-fan",
            kind="parallel-fanout",
            title="並列作業",
            project="app",
            current_node=spec.entry,
            state={"project": "app"},
            config={
                "project": "app",
                "title": "並列作業",
                "tasks": ["タスクA", "タスクB", "タスクC"],
                "coder": {"provider": "fake", "model": "m1"},
                "max_parallel": 5,  # Must be clamped by max_parallel_ceiling=2
                "use_worktree": True,
            },
        )
    )
    runner = StateGraphRunner(store)
    paused = asyncio.run(runner.run(spec, "wf-fan"))
    assert paused.status == "waiting_approval"
    assert runtime.peak_parallel <= 2
    assert len(runtime.worktrees_created) == 3
    assert "shared.py" in paused.state["overlapping_files"]
    assert "競合候補" in paused.pending_gate["preview"]

    done = asyncio.run(runner.run(spec, "wf-fan", resume_input={"decision": "approve"}))
    assert done.status == "complete"


def _fan(runtime, **config):
    store = MemoryCheckpointStore()
    spec = build_preset_graph("parallel-fanout", runtime)
    store.save(WorkflowSnapshot(id="f", kind="parallel-fanout", title="三つの作業", project="app", current_node=spec.entry, state={"project": "app"},
                                config={"project": "app", "title": "三つの作業", "tasks": ["A", "B", "C"], "coder": {"provider": "fake", "model": "m1"},
                                        "max_parallel": 3, "auto_commit": True, "auto_approve": ["finish_gate"], **config}))
    return asyncio.run(StateGraphRunner(store).run(spec, "f"))


def test_jobs_in_one_folder_run_one_by_one_and_make_one_commit():
    runtime = _FakeRuntime()
    done = _fan(runtime, use_worktree=False)
    assert done.status == "complete" and runtime.peak_parallel == 1 and runtime.worktrees_created == []
    assert done.state["overlapping_files"] == {}  # one after another they can't collide
    assert runtime.commits == [("app", "before-app", "三つの作業\n\n- A\n- B\n- C")]


def test_jobs_in_copies_are_committed_there():
    runtime = _FakeRuntime()
    runtime.git_diff_summary = lambda project, **_: _own_file(project)
    done = _fan(runtime, use_worktree=True)
    assert done.status == "complete"
    assert sorted(runtime.commits) == [(f"app-wt-{n}", f"before-app-wt-{n}", task) for n, task in enumerate("ABC", 1)]


async def _own_file(project: str) -> dict[str, Any]:
    return {"status": f"A {project}.py", "files": [f"{project}.py"], "diff": ""}


def test_a_failed_job_stops_the_ones_after_it_in_the_same_folder():
    class Failing(_FakeRuntime):
        async def run_turn(self, **values) -> TurnOutcome:
            turn = await super().run_turn(**values)
            return replace(turn, status="error", error={"code": "x", "message": "x"}) if values["prompt"].startswith("B") else turn

    runtime = Failing()
    waiting = _fan(runtime, use_worktree=False)
    assert waiting.status == "waiting_approval" and "2件の作業が失敗" in waiting.pending_gate["prompt"]
    assert [call["prompt"][0] for call in runtime.calls] == ["A", "B"] and runtime.commits == []


def test_the_commit_message_comes_from_the_reply():
    assert commit_message("できました\n```commit\nAdd x\n\n- why\n```\n") == "Add x\n\n- why"
    assert commit_message("```commit\nOld\n```\n```commit\nNew\n```") == "New"
    assert commit_message("```\nno\n```") == commit_message("```commit\n```") == ""


# --- HTTP API + SQLite + Inbox + Restart durability tests ------------------------------------------------


def test_workflow_api_inbox_gate_and_server_restart_durability(tmp_path):
    settings = make_settings(tmp_path, omni_allow_terminal=True)
    _init_git_repo(settings.omni_projects_dir / "app")

    def build_app():
        providers = {
            "fake": FakeProvider("fake", chunks=["計画または実装完了"]),
            "other": FakeProvider("other", chunks=['{"verdict": "pass", "summary": "問題なし", "issues": []}']),
        }
        return create_app(settings, web_dist=Path("/nonexistent"), registry=Registry(settings, providers), agents={})

    # Server instance #1: start plan-code-review and pause at plan_gate.
    with TestClient(build_app()) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        assert client.get("/api/workflows/presets").status_code == 200

        created = client.post(
            "/api/workflows",
            json={
                "kind": "plan-code-review",
                "project": "app",
                "goal": "README を改善する",
                "coder": {"provider": "fake", "model": "m1"},
                "evaluator": {"provider": "other", "model": "m1"},
                "use_worktree": False,
            },
        )
        assert created.status_code == 202, created.text
        wf_id = created.json()["id"]

        waiting = _wait_workflow(client, wf_id, {"waiting_approval", "failed"})
        assert waiting["status"] == "waiting_approval"
        assert waiting["pending_gate"]["node_id"] == "plan_gate"

        # Gate appears in existing /api/inbox approvals.
        inbox = client.get("/api/inbox").json()
        assert len(inbox["approvals"]) == 1
        assert inbox["approvals"][0]["kind"] == "workflow_gate"
        assert inbox["approvals"][0]["workflow_id"] == wf_id

    # Server instance #2 (simulated restart with same SQLite DB): checkpoint survives and resumes cleanly.
    with TestClient(build_app()) as client2:
        assert client2.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        inbox2 = client2.get("/api/inbox").json()
        assert len(inbox2["approvals"]) == 1
        assert inbox2["approvals"][0]["workflow_id"] == wf_id

        # Approve plan_gate -> coder + evaluator run -> finish_gate.
        res = client2.post(f"/api/workflows/{wf_id}/gate", json={"decision": "approve", "comment": ""})
        assert res.status_code == 200
        waiting2 = _wait_workflow(client2, wf_id, {"waiting_approval", "failed", "complete"})
        assert waiting2["status"] == "waiting_approval"
        assert waiting2["pending_gate"]["node_id"] == "finish_gate"

        # Approve finish_gate -> complete, and inbox clears.
        res2 = client2.post(f"/api/workflows/{wf_id}/gate", json={"decision": "approve", "comment": ""})
        assert res2.status_code == 200
        final = _wait_workflow(client2, wf_id, {"complete", "failed"})
        assert final["status"] == "complete"
        assert client2.get("/api/inbox").json() == {"approvals": [], "working": [], "graphs": []}


def test_interrupted_workflow_can_resume_and_waiting_can_cancel(tmp_path):
    settings = make_settings(tmp_path, omni_allow_terminal=True)
    _init_git_repo(settings.omni_projects_dir / "app")
    providers = {"fake": FakeProvider("fake", chunks=["ok"])}
    app = create_app(settings, web_dist=Path("/nonexistent"), registry=Registry(settings, providers), agents={})

    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
        created = client.post(
            "/api/workflows",
            json={
                "kind": "plan-code-review",
                "project": "app",
                "goal": "キャンセル検証",
                "coder": {"provider": "fake", "model": "m1"},
                "use_worktree": False,
            },
        ).json()
        wf_id = created["id"]
        _wait_workflow(client, wf_id, {"waiting_approval"})
        assert client.post(f"/api/workflows/{wf_id}/cancel").json() == {"cancelled": True}
        assert client.get(f"/api/workflows/{wf_id}").json()["status"] == "cancelled"

        # Seed an interrupted verify-fix workflow and verify /resume completes it.
        wf2 = client.post(
            "/api/workflows",
            json={
                "kind": "verify-fix",
                "project": "app",
                "goal": "中断からの再開テスト",
                "coder": {"provider": "fake", "model": "m1"},
                "verify_command": "python3 -B -c 'print(\"ok\")'",
                "use_worktree": False,
            },
        ).json()
        _wait_workflow(client, wf2["id"], {"complete", "failed"})

        with app.state.sessions.begin() as session:
            row = session.get(WorkflowRun, wf2["id"])
            assert row is not None
            row.status = "interrupted"
            row.current_node = "coder_verify"
        resumed = client.post(f"/api/workflows/{wf2['id']}/resume")
        assert resumed.status_code == 200
        done = _wait_workflow(client, wf2["id"], {"complete", "failed"})
        assert done["status"] == "complete"


def test_catalog_graph_matches_the_graph_that_runs():
    """The picture on the screen comes from the catalog, so it must describe the real nodes and routes."""
    routes = {
        "plan-code-review": [
            ("plan_gate", {"plan_decision": "revise"}), ("plan_gate", {"plan_decision": "approve"}),
            ("verifier", {"trial": {"verdict": "revise"}, "trial_round": 1}),
            ("evaluator", {"evaluation": {"verdict": "revise"}, "review_round": 1}),
            ("evaluator", {"evaluation": {"verdict": "pass"}, "review_round": 1}),
            ("finish_gate", {"finish_decision": "revise"}), ("finish_gate", {"finish_decision": "approve"}),
        ],
        "parallel-fanout": [("finish_gate", {"finish_decision": "approve"})],
    }
    for preset in PRESET_CATALOG:
        spec = build_preset_graph(preset["kind"], _FakeRuntime())
        nodes = {node["id"]: node for node in preset["graph"]["nodes"]}
        assert list(nodes) == list(spec.nodes) and next(iter(nodes)) == spec.entry
        for node_id, node in nodes.items():
            assert (node["role"] == "human") == (spec.nodes[node_id].node_type == "human_gate")
        drawn = {(edge["from"], edge["to"]) for edge in preset["graph"]["edges"]}
        taken = {(node_id, spec.edges[node_id]({})) for node_id in spec.nodes}
        taken |= {(node_id, spec.edges[node_id](state)) for node_id, state in routes.get(preset["kind"], [])}
        assert drawn == {edge for edge in taken if edge[1] != END}


def test_coder_models_go_to_opencode_like_in_a_conversation(tmp_path):
    from types import SimpleNamespace

    from omniws.agents.opencode import OpenCodeAgent

    seen: list[str] = []

    class Recorder:
        model_ref = staticmethod(OpenCodeAgent.model_ref)

        def installed(self) -> bool:
            return True

        async def run(self, turn):
            seen.append(turn.model)
            yield {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "ok"}}

    async def coder(provider: str, model: str, **settings) -> TurnOutcome:
        config = make_settings(tmp_path, **settings)
        (config.omni_projects_dir / "app").mkdir(parents=True, exist_ok=True)
        state = SimpleNamespace(settings=config, agents={"opencode": Recorder()}, registry=Registry(config, {}))
        return await AppWorkflowRuntime(state).run_turn(
            project="app", target=ModelTarget(provider, model), prompt="p", mode="code",
            fresh_session=True, budget=None, metadata={},
        )

    assert asyncio.run(coder("opencode_free", "opencode/alpha", omni_allow_opencode_free=True)).status == "complete"
    assert asyncio.run(coder("gemini", "neon")).status == "complete"
    assert seen == ["opencode/alpha", "google/neon"]
    # Not allowed in .env: never reaches the agent
    assert asyncio.run(coder("opencode_free", "opencode/alpha")).status == "error" and len(seen) == 2


def test_a_parallel_run_is_named_after_its_tasks(tmp_path):
    settings = make_settings(tmp_path)
    _init_git_repo(settings.omni_projects_dir / "app")
    registry = Registry(settings, {"fake": FakeProvider("fake", chunks=["ok"])})
    with TestClient(create_app(settings, web_dist=Path("/nonexistent"), registry=registry, agents={})) as client:
        assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200

        def title(tasks: list[str]) -> str:
            made = client.post("/api/workflows", json={"kind": "parallel-fanout", "project": "app", "tasks": tasks,
                                                       "coder": {"provider": "fake", "model": "fake-model"}})
            assert made.status_code < 300, made.text
            _wait_workflow(client, made.json()["id"], {"waiting_approval", "complete", "failed"})
            client.post(f"/api/workflows/{made.json()['id']}/cancel")  # the next one works in the same folder
            return made.json()["title"]

        assert title(["画面を直す\n詳細", "試験を足す", "説明を書く"]) == "画面を直す（ほか 2 件）"
        assert title(["画面を直す"]) == "画面を直す"

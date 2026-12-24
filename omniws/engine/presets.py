"""Layer 3 built-in graph presets: Verify-Fix, Plan-Code-Review (cross-model), and Parallel Fan-out."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from .graph import END, GateSpec, GraphSpec, NodeContext, NodeResult, NodeSpec
from .harness import RunBudget, VerifyContract, VerifyResult
from .loop import LoopBudget, LoopEvent, TurnOutcome, run_verify_fix_loop

def _node(node_id: str, label: str, role: str, description: str, *, loop: bool = False) -> dict[str, Any]:
    return {"id": node_id, "label": label, "role": role, "description": description, "loop": loop}


# What the screen shows of each preset. `graph` mirrors the GraphSpec built below (tests keep the two in step):
# roles are "ai" (a model works), "human" (waits for the user) and "system" (no tokens); an edge pointing to an
# earlier node is a way back, and `loop` marks a node that repeats inside itself until the check passes.
PRESET_CATALOG: list[dict[str, Any]] = [
    {
        "kind": "verify-fix",
        "name": "実装して自動チェック",
        "description": "実装したあと検証コマンドを動かし、通るまで自動で直します。",
        "best_for": "小さな修正・バグ直し",
        "supports_evaluator": False,
        "supports_tasks": False,
        "supports_worktree": True,
        "default_worktree": False,
        "graph": {
            "nodes": [
                _node("worktree", "作業場所", "system", "作業するフォルダを用意します"),
                _node("coder_verify", "実装と検証", "ai", "実装し、検証コマンドが通るまで直します", loop=True),
            ],
            "edges": [{"from": "worktree", "to": "coder_verify", "label": ""}],
        },
    },
    {
        "kind": "plan-code-review",
        "name": "計画 → 実装 → レビュー",
        "description": "先に計画を見せ、承認したら実装します。別のモデルが差分を確認し、最後にあなたが確かめます。",
        "best_for": "機能の追加・大きめの変更",
        "supports_evaluator": True,
        "supports_tasks": False,
        "supports_worktree": True,
        "default_worktree": True,
        "graph": {
            "nodes": [
                _node("planner", "計画", "ai", "変更するファイルと手順をまとめます"),
                _node("plan_gate", "計画の承認", "human", "計画を読んで、進めるか直すかを決めます"),
                _node("worktree", "作業場所", "system", "作業するフォルダを用意します"),
                _node("coder", "実装と検証", "ai", "計画どおりに実装し、検証コマンドが通るまで直します", loop=True),
                _node("evaluator", "レビュー", "ai", "別のモデルが差分を確認します"),
                _node("finish_gate", "最終確認", "human", "結果を見て、完了か追加修正かを決めます"),
            ],
            "edges": [
                {"from": "planner", "to": "plan_gate", "label": ""},
                {"from": "plan_gate", "to": "planner", "label": "計画を直す"},
                {"from": "plan_gate", "to": "worktree", "label": ""},
                {"from": "worktree", "to": "coder", "label": ""},
                {"from": "coder", "to": "evaluator", "label": ""},
                {"from": "evaluator", "to": "coder", "label": "要修正"},
                {"from": "evaluator", "to": "finish_gate", "label": ""},
                {"from": "finish_gate", "to": "coder", "label": "追加修正"},
            ],
        },
    },
    {
        "kind": "parallel-fanout",
        "name": "並列で分担",
        "description": "独立した作業を同時に進め、同じファイルを変えていないか確かめてから確認を求めます。",
        "best_for": "互いに関係のない複数の作業",
        "supports_evaluator": False,
        "supports_tasks": True,
        "supports_worktree": True,
        "default_worktree": True,
        "graph": {
            "nodes": [
                _node("fanout", "並列で実装", "ai", "作業ごとに実装し、検証コマンドが通るまで直します", loop=True),
                _node("aggregate", "結果の集約", "system", "結果をまとめ、変更の重なりを調べます"),
                _node("finish_gate", "最終確認", "human", "結果を見て完了にします"),
            ],
            "edges": [
                {"from": "fanout", "to": "aggregate", "label": ""},
                {"from": "aggregate", "to": "finish_gate", "label": ""},
            ],
        },
    },
]


@dataclass(frozen=True)
class ModelTarget:
    provider: str
    model: str
    effort: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ModelTarget | None:
        if not isinstance(data, dict):
            return None
        provider = str(data.get("provider") or "").strip()
        model = str(data.get("model") or "").strip()
        if not provider or not model:
            return None
        effort = data.get("effort")
        return cls(provider=provider, model=model, effort=str(effort) if effort else None)


class WorkflowRuntime(Protocol):
    """Side-effect adapter injected by the app (or a test double) into pure graph presets."""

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
    ) -> TurnOutcome: ...

    async def verify(
        self,
        *,
        project: str,
        contract: VerifyContract,
        cached_ok_hash: str | None,
    ) -> VerifyResult: ...

    def state_hash(self, project: str) -> str: ...

    async def git_diff_summary(self, project: str, *, max_chars: int = 8000) -> dict[str, Any]: ...

    async def create_worktree(self, source_project: str, title: str) -> dict[str, Any]: ...


EMPTY_PLAN = ("前回は返答の本文が空でした。ファイルを読めない場合も、分かる範囲の計画と、確認が必要な前提を、"
              "この返答の本文に Markdown で書いてください。")


def verdict_text(evaluation: dict[str, Any]) -> str:
    if evaluation.get("unclear") or evaluation.get("verdict") not in ("pass", "revise"):
        return "合否を読み取れませんでした"
    return "合格" if evaluation["verdict"] == "pass" else "要修正"


_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def parse_evaluator_verdict(text: str) -> dict[str, Any]:
    """Parse structured verdict JSON from an evaluator model with safe fallback."""
    candidates: list[str] = []
    match = _JSON_FENCE.search(text)
    if match:
        candidates.append(match.group(1))
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        candidates.append(stripped)
    brace_start = stripped.find("{")
    brace_end = stripped.rfind("}")
    if 0 <= brace_start < brace_end:
        candidates.append(stripped[brace_start : brace_end + 1])

    for raw in candidates:
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("verdict") in ("pass", "revise"):
            issues = [str(item).strip() for item in (obj.get("issues") or []) if str(item).strip()]
            return {
                "verdict": obj["verdict"],
                "summary": str(obj.get("summary") or "").strip(),
                "issues": issues[:20],
            }

    lowered = stripped.lower()
    if "revise" in lowered or "要修正" in stripped or "不合格" in stripped:
        return {"verdict": "revise", "summary": stripped[:600], "issues": [stripped[:600]], "unclear": True}
    # Good enough to show to a person, not to approve by itself
    return {"verdict": "pass", "summary": stripped[:600] or "問題なし", "issues": [], "unclear": True}


def _automatic(ctx: NodeContext) -> bool:
    """The user let this gate pass by itself (each gate still has its own conditions)."""
    return ctx.node_id in (ctx.config.get("auto_approve") or [])


def _contract_from_config(config: dict[str, Any]) -> VerifyContract | None:
    raw = config.get("verify_contract")
    if isinstance(raw, dict) and str(raw.get("command") or "").strip():
        return VerifyContract.from_dict(raw)
    cmd = str(config.get("verify_command") or "").strip()
    if cmd:
        return VerifyContract(command=cmd, timeout=int(config.get("verify_timeout") or 60))
    return None


def _loop_budget_from_config(config: dict[str, Any]) -> LoopBudget:
    run_budget = RunBudget.from_dict(config.get("run_budget"))
    return LoopBudget(
        max_attempts=int(config.get("max_attempts") or 3),
        max_total_seconds=config.get("max_total_seconds"),
        max_total_tokens=config.get("max_total_tokens"),
        max_stagnant_attempts=int(config.get("max_stagnant_attempts") or 1),
        run_budget=run_budget if run_budget.active() else None,
    )


def _target_for(config: dict[str, Any], key: str, fallback: str = "coder") -> ModelTarget:
    target = ModelTarget.from_dict(config.get(key)) or ModelTarget.from_dict(config.get(fallback))
    if target is None:
        raise ValueError(f"モデル指定（{key}）がありません")
    return target


async def _run_coder_with_optional_verify(
    runtime: WorkflowRuntime,
    ctx: NodeContext,
    *,
    project: str,
    target: ModelTarget,
    prompt: str,
    global_max_attempts: int,
    fresh_first_turn: bool = False,
    task: int | None = None,
) -> tuple[bool, str, dict[str, Any], dict[str, Any]]:
    """Run coder turn directly, or wrapped in Verify-Fix loop when a verify contract is configured."""
    contract = _contract_from_config(ctx.config)
    loop_budget = _loop_budget_from_config(ctx.config)
    about = {"workflow_id": ctx.workflow_id, "node_id": ctx.node_id, "step_seq": ctx.step_seq, "task": task}

    if contract is None:
        turn = await runtime.run_turn(
            project=project,
            target=target,
            prompt=prompt,
            mode="code",
            fresh_session=fresh_first_turn,
            budget=loop_budget.run_budget,
            metadata={**about, "attempt": 1},
        )
        ok = turn.status == "complete"
        summary = (turn.text.strip().splitlines()[0] if turn.text.strip() else turn.status)[:200]
        return ok, summary, dict(turn.usage), {"turn_status": turn.status, "text": turn.text, "error": turn.error}

    async def run_turn(turn_prompt: str, fresh: bool, meta: dict[str, Any]) -> TurnOutcome:
        return await runtime.run_turn(
            project=project,
            target=target,
            prompt=turn_prompt,
            mode="code",
            fresh_session=fresh,
            budget=loop_budget.run_budget,
            metadata={**about, **meta},
        )

    async def verify_fn(cached_hash: str | None) -> VerifyResult:
        return await runtime.verify(project=project, contract=contract, cached_ok_hash=cached_hash)

    async def on_loop_event(ev: LoopEvent) -> None:
        await ctx.emit("loop", {"node_id": ctx.node_id, "step_seq": ctx.step_seq, "task": task, "kind": ev.kind, "attempt": ev.attempt, "data": ev.data})

    loop_res = await run_verify_fix_loop(
        prompt,
        contract,
        run_turn,
        verify_fn,
        state_hash_fn=lambda: runtime.state_hash(project),
        budget=loop_budget,
        global_max_attempts=global_max_attempts,
        fresh_first_turn=fresh_first_turn,
        on_event=on_loop_event,
    )
    return loop_res.ok, loop_res.reason, dict(loop_res.total_usage), loop_res.to_dict()


# --- Preset 1: verify-fix --------------------------------------------------------------------------------


def build_verify_fix_graph(runtime: WorkflowRuntime, *, global_max_attempts: int = 5) -> GraphSpec:
    async def maybe_worktree(ctx: NodeContext) -> NodeResult:
        source = str(ctx.state.get("project") or ctx.config["project"])
        if not ctx.config.get("use_worktree"):
            return NodeResult(status="ok", state_patch={"work_project": source}, summary=f"作業フォルダ: {source}")
        wt = await runtime.create_worktree(source, ctx.config.get("title") or "verify-fix")
        return NodeResult(
            status="ok",
            state_patch={"work_project": wt["project"], "worktree": wt},
            summary=f"Worktree 作成: {wt['project']} ({wt.get('branch', '')})",
        )

    async def coder_verify(ctx: NodeContext) -> NodeResult:
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        target = _target_for(ctx.config, "coder")
        goal = str(ctx.config.get("goal") or "").strip()
        ok, summary, usage, detail = await _run_coder_with_optional_verify(
            runtime,
            ctx,
            project=project,
            target=target,
            prompt=goal,
            global_max_attempts=global_max_attempts,
        )
        if not ok:
            return NodeResult(
                status="fail",
                state_patch={"verify_loop": detail},
                summary=summary,
                usage=usage,
                error={"code": "verify_failed", "message": summary},
            )
        return NodeResult(status="ok", state_patch={"verify_loop": detail}, summary=summary, usage=usage)

    return GraphSpec(
        kind="verify-fix",
        entry="worktree",
        nodes={
            "worktree": NodeSpec("worktree", "worktree_create", maybe_worktree),
            "coder_verify": NodeSpec("coder_verify", "verify_loop", coder_verify),
        },
        edges={
            "worktree": lambda _s: "coder_verify",
            "coder_verify": lambda _s: END,
        },
        max_steps=10,
    )


# --- Preset 2: plan-code-review (Cross-model) ------------------------------------------------------------


def build_plan_code_review_graph(runtime: WorkflowRuntime, *, global_max_attempts: int = 5) -> GraphSpec:
    async def planner(ctx: NodeContext) -> NodeResult:
        project = str(ctx.config["project"])
        target = _target_for(ctx.config, "planner", fallback="coder")
        goal = str(ctx.config.get("goal") or "").strip()
        feedback = str(ctx.state.get("plan_feedback") or "").strip()
        prompt_lines = [
            "以下の目標について、実装前の作業計画を簡潔な Markdown で作成してください（まだファイルは変更しないでください）。",
            "- 変更対象ファイル",
            "- 実装手順",
            "- 確認・テスト方法",
            "計画は、この返答の本文にすべて書いてください。ファイルや計画用のツールには書かないでください。",
            "",
            f"# 目標\n{goal}",
        ]
        if feedback:
            prompt_lines.extend(["", f"# 人間からの修正指示\n{feedback}"])
        usage: dict[str, Any] = {}
        plan_text = ""
        for attempt in (1, 2):  # an empty reply gets one more try, with the reason
            turn = await runtime.run_turn(
                project=project,
                target=target,
                prompt="\n".join([*prompt_lines, *(["", EMPTY_PLAN] if attempt > 1 else [])]),
                mode="chat",
                fresh_session=True,
                budget=RunBudget.from_dict(ctx.config.get("run_budget")),
                metadata={"workflow_id": ctx.workflow_id, "node_id": "planner", "step_seq": ctx.step_seq, "attempt": attempt},
            )
            for key, value in turn.usage.items():
                if isinstance(value, (int, float)):
                    usage[key] = usage.get(key, 0) + value
            plan_text = turn.text.strip() or turn.proposal.strip()
            if turn.status != "complete" or plan_text:
                break
        if turn.status != "complete":
            return NodeResult(
                status="fail",
                summary="計画の作成に失敗しました",
                usage=usage,
                error=turn.error or {"code": "planner_failed", "message": "計画の作成に失敗しました"},
            )
        return NodeResult(
            status="ok",
            state_patch={"plan": plan_text, "plan_feedback": ""},
            summary=(plan_text.splitlines()[0] if plan_text else "計画が空でした（2回試しました）")[:160],
            usage=usage,
        )

    async def plan_gate(ctx: NodeContext) -> NodeResult:
        if ctx.resume_input is None and _automatic(ctx) and str(ctx.state.get("plan") or "").strip():
            return NodeResult(status="ok", state_patch={"plan_decision": "approve", "plan_feedback": ""}, summary="自動で承認しました")
        if ctx.resume_input is None and not str(ctx.state.get("plan") or "").strip():
            # Nothing to approve: an implementation without a plan is not what was asked for
            return NodeResult(
                status="wait_human",
                summary="計画が空のため待機",
                gate=GateSpec(
                    node_id="plan_gate",
                    title="計画が空でした",
                    prompt="AI が2回とも計画を本文に書きませんでした。指示を足してやり直すか、別のモデルで始めてください。",
                    preview="",
                    options=("revise", "reject"),
                ),
            )
        if ctx.resume_input is None:
            return NodeResult(
                status="wait_human",
                summary="計画の承認待ち",
                gate=GateSpec(
                    node_id="plan_gate",
                    title="実装計画の承認",
                    prompt="この計画で実装に進めてよいですか？",
                    preview=str(ctx.state.get("plan") or "")[:40_000],
                    options=("approve", "revise", "reject"),
                ),
            )
        decision = str(ctx.resume_input.get("decision") or "approve")
        comment = str(ctx.resume_input.get("comment") or "").strip()
        patch: dict[str, Any] = {"plan_decision": decision, "plan_feedback": comment}
        if decision == "reject":
            return NodeResult(status="ok", state_patch=patch, summary="計画が却下されたため終了します")
        if decision == "revise":
            return NodeResult(status="ok", state_patch=patch, summary=f"計画の修正を指示: {comment[:100]}")
        return NodeResult(status="ok", state_patch=patch, summary="計画を承認しました")

    async def worktree(ctx: NodeContext) -> NodeResult:
        if ctx.state.get("work_project"):
            return NodeResult(status="ok", summary=f"作業フォルダ継続: {ctx.state['work_project']}")
        source = str(ctx.config["project"])
        if not ctx.config.get("use_worktree", True):
            return NodeResult(status="ok", state_patch={"work_project": source}, summary=f"作業フォルダ: {source}")
        wt = await runtime.create_worktree(source, ctx.config.get("title") or "plan-code-review")
        return NodeResult(
            status="ok",
            state_patch={"work_project": wt["project"], "worktree": wt},
            summary=f"Worktree 作成: {wt['project']} ({wt.get('branch', '')})",
        )

    async def coder(ctx: NodeContext) -> NodeResult:
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        target = _target_for(ctx.config, "coder")
        goal = str(ctx.config.get("goal") or "").strip()
        plan = str(ctx.state.get("plan") or "").strip()
        review_feedback = str(ctx.state.get("review_feedback") or "").strip()
        lines = [f"# 目標\n{goal}", "", f"# 承認された計画\n{plan}"]
        if review_feedback:
            lines.extend(["", "# 別モデルレビューからの修正指摘", review_feedback, "", "指摘事項を修正し、検証を通してください。"])
        else:
            lines.extend(["", "計画に従って実装し、必要なテストを追加してください。"])

        ok, summary, usage, detail = await _run_coder_with_optional_verify(
            runtime,
            ctx,
            project=project,
            target=target,
            prompt="\n".join(lines),
            global_max_attempts=global_max_attempts,
            fresh_first_turn=bool(review_feedback),
        )
        if not ok:
            return NodeResult(
                status="fail",
                state_patch={"coder_result": detail},
                summary=summary,
                usage=usage,
                error={"code": "coder_failed", "message": summary},
            )
        return NodeResult(status="ok", state_patch={"coder_result": detail, "review_feedback": ""}, summary=summary, usage=usage)

    async def evaluator(ctx: NodeContext) -> NodeResult:
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        target = _target_for(ctx.config, "evaluator", fallback="coder")
        diff_info = await runtime.git_diff_summary(project, max_chars=24_000)
        review_round = int(ctx.state.get("review_round") or 0) + 1
        prompt = "\n".join([
            "あなたは独立したコードレビュー担当（Evaluator）です。ファイルは変更せず、以下の目標・計画・Git 差分を厳密に採点してください。",
            "必ず次の JSON 形式だけを返してください:",
            '```json\n{"verdict": "pass" | "revise", "summary": "要約", "issues": ["問題点1", ...]}\n```',
            "",
            f"# 目標\n{ctx.config.get('goal') or ''}",
            "",
            f"# 計画\n{ctx.state.get('plan') or ''}",
            "",
            f"# 変更ファイル一覧\n{diff_info.get('status') or '(変更なし)'}",
            "",
            f"# Git 差分抜粋\n```diff\n{diff_info.get('diff') or ''}\n```",
        ])
        turn = await runtime.run_turn(
            project=project,
            target=target,
            prompt=prompt,
            mode="chat",
            fresh_session=True,
            budget=RunBudget.from_dict(ctx.config.get("run_budget")),
            metadata={"workflow_id": ctx.workflow_id, "node_id": "evaluator", "step_seq": ctx.step_seq, "review_round": review_round},
        )
        if turn.status != "complete":
            return NodeResult(
                status="fail",
                summary="レビュー実行に失敗しました",
                usage=turn.usage,
                error=turn.error or {"code": "evaluator_failed", "message": "レビュー実行に失敗しました"},
            )
        parsed = parse_evaluator_verdict(turn.text)
        feedback = "\n".join(f"- {issue}" for issue in parsed["issues"]) if parsed["issues"] else parsed["summary"]
        return NodeResult(
            status="ok",
            state_patch={
                "review_round": review_round,
                "evaluation": parsed,
                "review_feedback": feedback if parsed["verdict"] == "revise" else "",
                "diff_summary": diff_info,
            },
            summary=f"評価（第{review_round}回）: {verdict_text(parsed)} · {parsed['summary'][:120]}",
            usage=turn.usage,
        )

    async def finish_gate(ctx: NodeContext) -> NodeResult:
        if ctx.resume_input is None:
            evaluation = ctx.state.get("evaluation") or {}
            diff_info = ctx.state.get("diff_summary") or {}
            stopped = ("レビューが修正を求めています" if evaluation.get("verdict") != "pass"
                       else "レビューの結果を読み取れませんでした" if evaluation.get("unclear")
                       else "変更されたファイルがありません" if not diff_info.get("files") else "")
            if _automatic(ctx) and not stopped:
                return NodeResult(status="ok", state_patch={"finish_decision": "approve"}, summary="レビューに合格したため、自動で承認しました")
            preview = "\n\n".join(
                part
                for part in (
                    f"作業フォルダ: {ctx.state.get('work_project') or ctx.config['project']}",
                    f"レビュー結果: {verdict_text(evaluation)} — {evaluation.get('summary', '')}",
                    f"変更ファイル:\n{diff_info.get('status') or '(変更なし)'}",
                )
                if part
            )
            return NodeResult(
                status="wait_human",
                summary="完了確認待ち",
                gate=GateSpec(
                    node_id="finish_gate",
                    title="実装結果の最終確認",
                    prompt=f"自動では承認しませんでした: {stopped}。" if _automatic(ctx) else "この結果で完了にしてよいですか？",
                    preview=preview[:4000],
                    options=("approve", "revise", "reject"),
                ),
            )
        decision = str(ctx.resume_input.get("decision") or "approve")
        comment = str(ctx.resume_input.get("comment") or "").strip()
        patch: dict[str, Any] = {"finish_decision": decision}
        if decision == "revise":
            patch["review_feedback"] = comment or "人間からの追加修正依頼"
            return NodeResult(status="ok", state_patch=patch, summary=f"追加修正へ差し戻し: {comment[:100]}")
        return NodeResult(status="ok", state_patch=patch, summary="最終確認が完了しました" if decision == "approve" else "却下して終了しました")

    max_review_rounds = max(1, min(int(4), 4))

    def after_plan_gate(state: dict[str, Any]) -> str:
        decision = state.get("plan_decision")
        if decision == "revise":
            return "planner"
        if decision == "reject":
            return END
        return "worktree"

    def after_evaluator(state: dict[str, Any]) -> str:
        evaluation = state.get("evaluation") or {}
        configured_rounds = int(state.get("max_review_rounds") or 2)
        cap = max(1, min(configured_rounds, max_review_rounds))
        if evaluation.get("verdict") == "revise" and int(state.get("review_round") or 0) < cap:
            return "coder"
        return "finish_gate"

    def after_finish_gate(state: dict[str, Any]) -> str:
        if state.get("finish_decision") == "revise":
            return "coder"
        return END

    return GraphSpec(
        kind="plan-code-review",
        entry="planner",
        nodes={
            "planner": NodeSpec("planner", "agent_turn", planner),
            "plan_gate": NodeSpec("plan_gate", "human_gate", plan_gate),
            "worktree": NodeSpec("worktree", "worktree_create", worktree),
            "coder": NodeSpec("coder", "verify_loop", coder),
            "evaluator": NodeSpec("evaluator", "evaluator", evaluator),
            "finish_gate": NodeSpec("finish_gate", "human_gate", finish_gate),
        },
        edges={
            "planner": lambda _s: "plan_gate",
            "plan_gate": after_plan_gate,
            "worktree": lambda _s: "coder",
            "coder": lambda _s: "evaluator",
            "evaluator": after_evaluator,
            "finish_gate": after_finish_gate,
        },
        max_steps=30,
    )


# --- Preset 3: parallel-fanout (Fan-out / Fan-in) --------------------------------------------------------


def build_parallel_fanout_graph(
    runtime: WorkflowRuntime,
    *,
    global_max_attempts: int = 5,
    max_parallel_ceiling: int = 3,
) -> GraphSpec:
    async def fanout(ctx: NodeContext) -> NodeResult:
        raw_tasks = [str(item).strip() for item in (ctx.config.get("tasks") or []) if str(item).strip()]
        if not raw_tasks:
            return NodeResult(
                status="fail",
                summary="並列実行するタスクが指定されていません",
                error={"code": "no_tasks", "message": "tasks に1件以上のタスクを指定してください"},
            )
        source = str(ctx.config["project"])
        target = _target_for(ctx.config, "coder")
        use_worktree = bool(ctx.config.get("use_worktree", True))
        requested_parallel = int(ctx.config.get("max_parallel") or max_parallel_ceiling)
        limit = max(1, min(requested_parallel, max_parallel_ceiling))
        sem = asyncio.Semaphore(limit)

        async def run_one(idx: int, task_text: str) -> dict[str, Any]:
            async with sem:
                work_project = source
                wt_info = None
                if use_worktree:
                    wt_info = await runtime.create_worktree(source, f"{idx + 1}. {task_text.splitlines()[0][:80]}")
                    work_project = wt_info["project"]
                ok, summary, usage, detail = await _run_coder_with_optional_verify(
                    runtime,
                    ctx,
                    project=work_project,
                    target=target,
                    prompt=task_text,
                    global_max_attempts=global_max_attempts,
                    fresh_first_turn=True,
                    task=idx + 1,
                )
                diff_info = await runtime.git_diff_summary(work_project, max_chars=2000)
                return {
                    "index": idx + 1,
                    "task": task_text,
                    "project": work_project,
                    "worktree": wt_info,
                    "ok": ok,
                    "summary": summary,
                    "usage": usage,
                    "detail": detail,
                    "changed_files": diff_info.get("files") or [],
                    "status_text": diff_info.get("status") or "",
                }

        results = await asyncio.gather(*(run_one(i, t) for i, t in enumerate(raw_tasks)))
        total_usage: dict[str, int] = {}
        for item in results:
            for key, val in (item.get("usage") or {}).items():
                if isinstance(val, (int, float)) and val > 0:
                    total_usage[key] = total_usage.get(key, 0) + int(val)
        succeeded = sum(1 for item in results if item["ok"])
        return NodeResult(
            status="ok",
            state_patch={"fanout_results": results},
            summary=f"並列実行完了: {succeeded}/{len(results)} 件成功（同時上限 {limit}）",
            usage=total_usage,
        )

    async def aggregate(ctx: NodeContext) -> NodeResult:
        results: list[dict[str, Any]] = list(ctx.state.get("fanout_results") or [])
        owners: dict[str, list[int]] = {}
        for item in results:
            for path in item.get("changed_files") or []:
                owners.setdefault(path, []).append(int(item["index"]))
        overlapping = {path: idxs for path, idxs in owners.items() if len(idxs) > 1}
        lines = []
        for item in results:
            mark = "OK" if item["ok"] else "NG"
            lines.append(f"- [{mark}] #{item['index']} ({item['project']}): {item['task'][:80]} — {item['summary']}")
        if overlapping:
            lines.append("")
            lines.append("競合候補（複数タスクが同じファイルを変更）:")
            for path, idxs in sorted(overlapping.items()):
                lines.append(f"- {path}: タスク {', '.join(f'#{i}' for i in idxs)}")
        report = "\n".join(lines)
        return NodeResult(
            status="ok",
            state_patch={"aggregate_report": report, "overlapping_files": overlapping},
            summary=f"集約完了（競合候補 {len(overlapping)} 件）",
        )

    async def finish_gate(ctx: NodeContext) -> NodeResult:
        failed = sum(1 for item in ctx.state.get("fanout_results") or [] if not item.get("ok"))
        stopped = f"{failed}件の作業が失敗しました" if failed else "同じファイルを変更した作業があります" if ctx.state.get("overlapping_files") else ""
        if ctx.resume_input is None and _automatic(ctx) and not stopped:
            return NodeResult(status="ok", state_patch={"finish_decision": "approve"}, summary="すべて成功し、変更の重なりもないため、自動で承認しました")
        if ctx.resume_input is None:
            return NodeResult(
                status="wait_human",
                summary="並列結果の確認待ち",
                gate=GateSpec(
                    node_id="finish_gate",
                    title="並列タスクの結果確認",
                    prompt=f"自動では承認しませんでした: {stopped}。" if _automatic(ctx) else "この結果で完了にしてよいですか？",
                    preview=str(ctx.state.get("aggregate_report") or "")[:40_000],
                    options=("approve", "reject"),
                ),
            )
        decision = str(ctx.resume_input.get("decision") or "approve")
        return NodeResult(
            status="ok",
            state_patch={"finish_decision": decision},
            summary="並列ワークフローを確認完了しました" if decision == "approve" else "却下して終了しました",
        )

    return GraphSpec(
        kind="parallel-fanout",
        entry="fanout",
        nodes={
            "fanout": NodeSpec("fanout", "parallel_map", fanout),
            "aggregate": NodeSpec("aggregate", "script", aggregate),
            "finish_gate": NodeSpec("finish_gate", "human_gate", finish_gate),
        },
        edges={
            "fanout": lambda _s: "aggregate",
            "aggregate": lambda _s: "finish_gate",
            "finish_gate": lambda _s: END,
        },
        max_steps=10,
    )


def build_preset_graph(
    kind: str,
    runtime: WorkflowRuntime,
    *,
    global_max_attempts: int = 5,
    max_parallel_ceiling: int = 3,
) -> GraphSpec:
    if kind == "verify-fix":
        return build_verify_fix_graph(runtime, global_max_attempts=global_max_attempts)
    if kind == "plan-code-review":
        return build_plan_code_review_graph(runtime, global_max_attempts=global_max_attempts)
    if kind == "parallel-fanout":
        return build_parallel_fanout_graph(
            runtime,
            global_max_attempts=global_max_attempts,
            max_parallel_ceiling=max_parallel_ceiling,
        )
    raise ValueError(f"未知のワークフロー種別です: {kind}")

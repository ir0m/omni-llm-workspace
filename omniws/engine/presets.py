"""Layer 3 built-in graph presets: Verify-Fix, Plan-Code-Review (cross-model), and Parallel Fan-out."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from .graph import END, GateSpec, GraphSpec, NodeContext, NodeResult, NodeSpec
from .harness import RunBudget, VerifyContract, VerifyResult, add_usage
from .loop import LoopBudget, LoopEvent, TurnOutcome, run_verify_fix_loop
from .router import ROUTER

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
                _node("commit", "コミット", "system", "このグラフが変えたファイルだけをコミットします"),
            ],
            "edges": [{"from": "worktree", "to": "coder_verify", "label": ""}, {"from": "coder_verify", "to": "commit", "label": ""}],
        },
    },
    {
        "kind": "plan-code-review",
        "name": "計画 → 実装 → レビュー",
        "description": "先に計画を見せ、承認したら実装します。別のモデルが動かして確かめ、差分を確認し、最後にあなたが確かめます。",
        "best_for": "機能の追加・大きめの変更",
        "supports_evaluator": True,
        "supports_tasks": False,
        "supports_worktree": True,
        "default_worktree": False,
        "graph": {
            "nodes": [
                _node("planner", "計画", "ai", "変更するファイルと手順をまとめます"),
                _node("plan_gate", "計画の承認", "human", "計画を読んで、進めるか直すかを決めます"),
                _node("worktree", "作業場所", "system", "作業するフォルダを用意します"),
                _node("coder", "実装と検証", "ai", "計画どおりに実装し、検証コマンドが通るまで直します", loop=True),
                _node("verifier", "実地確認", "ai", "実際に動かして、壊れないかを試します"),
                _node("evaluator", "レビュー", "ai", "別のモデルが差分を確認します"),
                _node("finish_gate", "最終確認", "human", "結果を見て、完了か追加修正かを決めます"),
                _node("commit", "コミット", "system", "このグラフが変えたファイルだけをコミットします"),
            ],
            "edges": [
                {"from": "planner", "to": "plan_gate", "label": ""},
                {"from": "plan_gate", "to": "planner", "label": "計画を直す"},
                {"from": "plan_gate", "to": "worktree", "label": ""},
                {"from": "worktree", "to": "coder", "label": ""},
                {"from": "coder", "to": "verifier", "label": ""},
                {"from": "verifier", "to": "coder", "label": "不合格"},
                {"from": "verifier", "to": "evaluator", "label": ""},
                {"from": "evaluator", "to": "coder", "label": "要修正"},
                {"from": "evaluator", "to": "finish_gate", "label": ""},
                {"from": "finish_gate", "to": "coder", "label": "追加修正"},
                {"from": "finish_gate", "to": "commit", "label": ""},
            ],
        },
    },
    {
        "kind": "parallel-fanout",
        "name": "複数の作業を実装",
        "description": "作業を1つずつ順番に進め、まとめて確認を求めます。作業コピーを使うと同時に進めます。",
        "best_for": "互いに関係のない複数の作業",
        "supports_evaluator": False,
        "supports_tasks": True,
        "supports_worktree": True,
        "default_worktree": False,
        "graph": {
            "nodes": [
                _node("fanout", "作業ごとに実装", "ai", "作業ごとに実装し、検証コマンドが通るまで直します", loop=True),
                _node("aggregate", "結果の集約", "system", "結果をまとめ、変更の重なりを調べます"),
                _node("finish_gate", "最終確認", "human", "結果を見て完了にします"),
                _node("commit", "コミット", "system", "このグラフが変えたファイルだけをコミットします"),
            ],
            "edges": [
                {"from": "fanout", "to": "aggregate", "label": ""},
                {"from": "aggregate", "to": "finish_gate", "label": ""},
                {"from": "finish_gate", "to": "commit", "label": ""},
            ],
        },
    },
    {
        "kind": "research",
        "name": "分担して調査",
        "description": "問いを3〜5件に分けて並行で調べ、1つの報告にまとめます。ファイルは変更しません。",
        "best_for": "調べもの・現状の把握・原因の調査",
        "supports_evaluator": False,
        "supports_tasks": False,
        "supports_worktree": False,
        "default_worktree": False,
        "graph": {
            "nodes": [
                _node("split", "分担", "ai", "問いを独立に調べられる項目に分けます"),
                _node("research", "調査", "ai", "項目ごとに並行して調べ、要点と根拠だけを返します"),
                _node("synthesis", "まとめ", "ai", "調べた結果を突き合わせ、1つの報告にします"),
            ],
            "edges": [
                {"from": "split", "to": "research", "label": ""},
                {"from": "research", "to": "synthesis", "label": ""},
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

    async def git_diff_summary(self, project: str, *, max_chars: int = 8000, base: str | None = None) -> dict[str, Any]: ...

    async def baseline(self, project: str, workflow_id: str) -> dict[str, str]:
        """Remembers a folder before the work: {"base": …}, or {"base_error": …} where that isn't possible."""
        ...

    async def commit(self, project: str, base: str, message: str) -> dict[str, Any]: ...

    async def create_worktree(self, source_project: str, title: str) -> dict[str, Any]: ...

    async def read_text(self, project: str, path: str) -> str | None: ...

    async def verify_steps(self, project: str, files: list[str]) -> list[tuple[str, str]]: ...


EMPTY_PLAN = ("前回は返答の本文が空でした。ファイルを読めない場合も、分かる範囲の計画と、確認が必要な前提を、"
              "この返答の本文に Markdown で書いてください。")


def verdict_text(evaluation: dict[str, Any]) -> str:
    if evaluation.get("unclear") and evaluation.get("criteria"):
        return "確認できない基準があります"
    if evaluation.get("unclear") or evaluation.get("verdict") not in ("pass", "revise"):
        return "合否を読み取れませんでした"
    return "合格" if evaluation["verdict"] == "pass" else "要修正"


_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


# What a review has to judge one by one; the verdict follows from these in code, not from the model's impression
CRITERIA = {
    "goal": "目標と計画を満たす（頼まれたことが抜けておらず、頼まれていない変更がない）",
    "correct": "正しく動く（境界値・異常な入力・エラー処理・既存の動作を含む）",
    "safe": "安全（秘密情報の露出、入力の検証漏れ、権限の緩み、データを失う操作がない）",
    "tests": "テストがある（変えた動作を確かめるテストがあり、既存のテストを弱めていない。テストが不要な変更なら pass とし、理由を書く）",
}
RUBRIC = "rubric"
# With "review_parts" each of these is reviewed on its own, at the same time
REVIEW_PARTS = (("正しさ", ("goal", "correct")), ("安全性", ("safe",)), ("テスト", ("tests",)))


def _json_objects(text: str) -> list[dict[str, Any]]:
    """The JSON objects a reply may consist of or contain, the most likely one first."""
    candidates: list[str] = []
    match = _JSON_FENCE.search(text)
    if match:
        candidates.append(match.group(1))
    stripped = text.strip()
    brace_start = stripped.find("{")
    brace_end = stripped.rfind("}")
    if 0 <= brace_start < brace_end:
        candidates.append(stripped[brace_start : brace_end + 1])
    found = []
    for raw in candidates:
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict):
            found.append(obj)
    return found


def _texts(value: Any, limit: int = 20) -> list[str]:
    return [str(item).strip() for item in value if str(item).strip()][:limit] if isinstance(value, list) else []


def parse_evaluator_verdict(text: str, wanted: tuple[str, ...] = ()) -> dict[str, Any]:
    """The verdict of a review. With `wanted` criteria it fails when one of them does, and is unclear when one is missing."""
    stripped = text.strip()
    for obj in _json_objects(text):
        issues = _texts(obj.get("issues"))
        summary = str(obj.get("summary") or "").strip()
        if wanted and isinstance(obj.get("criteria"), list):
            given = {str(item.get("id")): item for item in obj["criteria"] if isinstance(item, dict)}
            criteria = []
            for name in wanted:
                item = given.get(name) or {}
                verdict = item.get("verdict") if item.get("verdict") in ("pass", "revise") else "unclear"
                criteria.append({"id": name, "verdict": verdict, "evidence": str(item.get("evidence") or "").strip()[:2000]})
            return _judged(criteria, summary, issues, refused=obj.get("verdict") == "revise")
        if obj.get("verdict") in ("pass", "revise"):
            return {"verdict": obj["verdict"], "summary": summary, "issues": issues}

    lowered = stripped.lower()
    if "revise" in lowered or "要修正" in stripped or "不合格" in stripped:
        return {"verdict": "revise", "summary": stripped[:600], "issues": [stripped[:600]], "unclear": True}
    # Good enough to show to a person, not to approve by itself
    return {"verdict": "pass", "summary": stripped[:600] or "問題なし", "issues": [], "unclear": True}


def _judged(criteria: list[dict[str, Any]], summary: str, issues: list[str], *, refused: bool = False, unclear: bool = False) -> dict[str, Any]:
    failed = [item for item in criteria if item["verdict"] == "revise"]
    if not issues:
        issues = [item["evidence"] for item in failed if item["evidence"]]
    result = {"verdict": "revise" if failed or refused else "pass", "summary": summary, "issues": issues, "criteria": criteria}
    if result["verdict"] == "pass" and (unclear or any(item["verdict"] == "unclear" for item in criteria)):
        result["unclear"] = True
    return result


def merge_reviews(parts: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """One verdict of several reviews: it takes all of them to pass."""
    return _judged(
        [item for _name, part in parts for item in part.get("criteria") or []],
        "\n".join(f"{name}: {part['summary'] or verdict_text(part)}" for name, part in parts),
        [f"{name}: {issue}" for name, part in parts for issue in part["issues"]],
        refused=any(part["verdict"] == "revise" for _name, part in parts),
        unclear=any(part.get("unclear") for _name, part in parts),
    )


TRIAL_TEXT = {"pass": "合格", "revise": "問題あり", "unclear": "確認できず"}


def parse_trial(text: str, commands: list[str], changed: str) -> dict[str, Any]:
    """The outcome of trying the work out. A pass has to be backed by the record: something ran, and nothing was changed."""
    obj = next((item for item in _json_objects(text) if item.get("verdict") in TRIAL_TEXT), None)
    tried = [{"what": str(item.get("what") or "").strip()[:500], "result": str(item.get("result") or "").strip()[:1000], "ok": item.get("ok") is True}
             for item in ((obj or {}).get("tried") or []) if isinstance(item, dict)] if isinstance((obj or {}).get("tried") or [], list) else []
    issues = _texts((obj or {}).get("issues"))
    trial: dict[str, Any] = {
        "verdict": obj["verdict"] if obj else "unclear",
        "summary": str((obj or {}).get("summary") or "").strip() or text.strip()[:600],
        "tried": tried[:30],
        "issues": issues,
        "commands": [command[:300] for command in commands[:50]],
        "reason": "",
    }
    if trial["verdict"] == "pass" and (issues or any(not item["ok"] for item in tried)):
        trial["verdict"] = "revise"
    if trial["verdict"] == "revise":
        if changed:
            trial["reason"] = changed
        return trial
    trial["reason"] = ("確認の結果を読み取れませんでした" if obj is None else "コマンドを1つも実行していません" if not commands
                       else changed or ("動かして確かめられませんでした" if trial["verdict"] == "unclear" else ""))
    if trial["reason"]:
        trial["verdict"] = "unclear"
    return trial


def _turned_back(ctx: NodeContext) -> str:
    """The user brought back an earlier state of a copy: no check so far was about what is there now."""
    copies = (ctx.state.get("restored") or {}).values()
    return "作業コピーを前の状態に戻したため、これまでの確認結果は今の内容と合いません" if any(item.get("stale") for item in copies) else ""


def _finish_question(ctx: NodeContext) -> str:
    return "この結果で完了にしてよいですか？" + ("承認すると、このグラフの変更をコミットします。" if ctx.config.get("auto_commit") else "")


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


def _note_model(models: list[dict[str, str]], target: ModelTarget, turn: TurnOutcome) -> None:
    """Remembers the model that really worked, the latest one last (the target may have left the choice open)."""
    used = {"provider": str(turn.usage.get("resolvedProvider") or target.provider),
            "model": str(turn.usage.get("resolvedModel") or target.model)}
    if used in models:
        models.remove(used)
    models.append(used)


COMMIT_REQUEST = """

# コミット
コミットはアプリが最後に行います。自分では git commit を実行しないでください。
返答の最後に、この作業全体の変更を表すコミットメッセージを次の形で書いてください（プロジェクトに書き方の決まりがあれば従ってください）。
```commit
1行目に要約

必要なら本文
```"""
_COMMIT_FENCE = re.compile(r"```commit[ \t]*\n(.*?)\n?```", re.S)


def commit_message(text: str) -> str:
    """The message a model wrote for its work, or "" """
    found = _COMMIT_FENCE.findall(text)
    return found[-1].replace("\0", "").strip()[:4000] if found else ""


async def _place(runtime: WorkflowRuntime, ctx: NodeContext, *, copy: bool, title: str) -> NodeResult:
    """Where the work happens (the project's own folder unless a copy is wanted), and how it looks before."""
    source = str(ctx.state.get("project") or ctx.config["project"])
    made = await runtime.create_worktree(source, ctx.config.get("title") or title) if copy else None
    project = made["project"] if made else source
    before = await runtime.baseline(project, ctx.workflow_id)
    return NodeResult(
        status="ok",
        state_patch={"work_project": project, **({"worktree": made} if made else {}), **before},
        summary=f"Worktree 作成: {project} ({made.get('branch', '')})" if made else f"作業フォルダ: {project}",
    )


def _commit_node(runtime: WorkflowRuntime) -> NodeSpec:
    async def commit(ctx: NodeContext) -> NodeResult:
        """The work is done either way: what can't be committed stays in the folder, and the run says why."""
        if not ctx.config.get("auto_commit"):  # not wanted, or a run from before this step existed
            return NodeResult(status="ok", summary="コミットなし")
        title = str(ctx.config.get("title") or ctx.config.get("goal") or ctx.config["project"]).strip().splitlines()[0][:200]
        results = list(ctx.state.get("fanout_results") or [])
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        if not results:
            jobs = [(project, ctx.state, str(ctx.state.get("commit_message") or "") or title)]
        elif any(item.get("worktree") for item in results):
            jobs = [(item["project"], item, item.get("commit_message") or item["task"].splitlines()[0][:200]) for item in results]
        else:
            done = [str(item.get("commit_message") or item["task"]).splitlines()[0][:200] for item in results if item["ok"]]
            single = str(results[0].get("commit_message") or "") if len(results) == 1 else ""
            jobs = [(project, results[0], single or "\n".join([title, "", *(f"- {line}" for line in done)]).strip())]
        commits = []
        for name, before, message in jobs:
            base = str(before.get("base") or "")
            commits.append({"project": name, **(await runtime.commit(name, base, message) if base
                                                else {"error": before.get("base_error") or "作業前の状態を記録できませんでした"})})
        made = [f"{item['commit']} {item['subject']}" for item in commits if item.get("commit")]
        failed = [item["error"] for item in commits if item.get("error")]
        return NodeResult(
            status="ok",
            state_patch={"commits": commits},
            summary="\n".join([*(f"コミットしました: {line}" for line in made), *(f"コミットしませんでした: {reason}" for reason in failed)]) or "コミットする変更はありませんでした",
        )

    return NodeSpec("commit", "script", commit)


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
    about = {"workflow_id": ctx.workflow_id, "node_id": ctx.node_id, "step_seq": ctx.step_seq, "task": task,
             # Work that a check sent back is harder than it looked: the routing takes a stronger model
             "escalate": bool(ctx.state.get("review_feedback")),
             # The routing has to find another model to check it, so it has to be known which one did it
             "checked": ctx.node_id == "coder" and any((ctx.config.get(key) or {}).get("provider") == ROUTER for key in ("verifier", "evaluator" if ctx.config.get("evaluator") else "coder"))}
    authors: list[dict[str, str]] = []
    if ctx.config.get("auto_commit"):
        prompt += COMMIT_REQUEST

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
        _note_model(authors, target, turn)
        ok = turn.status == "complete"
        summary = (turn.text.strip().splitlines()[0] if turn.text.strip() else turn.status)[:200]
        return ok, summary, dict(turn.usage), {"turn_status": turn.status, "text": turn.text, "error": turn.error, "models": authors,
                                                    "commit_message": commit_message(turn.text)}

    written = ""

    async def run_turn(turn_prompt: str, fresh: bool, meta: dict[str, Any]) -> TurnOutcome:
        nonlocal written
        turn = await runtime.run_turn(
            project=project,
            target=target,
            prompt=turn_prompt,
            mode="code",
            fresh_session=fresh,
            budget=loop_budget.run_budget,
            metadata={**about, **meta},
        )
        _note_model(authors, target, turn)
        written = commit_message(turn.text) or written
        return turn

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
    return loop_res.ok, loop_res.reason, dict(loop_res.total_usage), {**loop_res.to_dict(), "models": authors, "commit_message": written}


# --- Preset 1: verify-fix --------------------------------------------------------------------------------


def build_verify_fix_graph(runtime: WorkflowRuntime, *, global_max_attempts: int = 5) -> GraphSpec:
    async def maybe_worktree(ctx: NodeContext) -> NodeResult:
        return await _place(runtime, ctx, copy=bool(ctx.config.get("use_worktree")), title="verify-fix")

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
        return NodeResult(status="ok", state_patch={"verify_loop": detail, "commit_message": detail["commit_message"]}, summary=summary, usage=usage)

    return GraphSpec(
        kind="verify-fix",
        entry="worktree",
        nodes={
            "worktree": NodeSpec("worktree", "worktree_create", maybe_worktree),
            "coder_verify": NodeSpec("coder_verify", "verify_loop", coder_verify),
            "commit": _commit_node(runtime),
        },
        edges={
            "worktree": lambda _s: "coder_verify",
            "coder_verify": lambda _s: "commit",
            "commit": lambda _s: END,
        },
        max_steps=10,
    )


# --- Preset 2: plan-code-review (Cross-model) ------------------------------------------------------------


def build_plan_code_review_graph(
    runtime: WorkflowRuntime,
    *,
    global_max_attempts: int = 5,
    max_parallel_ceiling: int = 3,
) -> GraphSpec:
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
            add_usage(usage, turn.usage)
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
        return await _place(runtime, ctx, copy=bool(ctx.config.get("use_worktree", True)), title="plan-code-review")

    async def coder(ctx: NodeContext) -> NodeResult:
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        target = _target_for(ctx.config, "coder")
        goal = str(ctx.config.get("goal") or "").strip()
        plan = str(ctx.state.get("plan") or "").strip()
        review_feedback = str(ctx.state.get("review_feedback") or "").strip()
        lines = [f"# 目標\n{goal}", "", f"# 承認された計画\n{plan}"]
        if review_feedback:
            source = {"verifier": "実地確認で見つかった問題", "user": "利用者からの修正の指示"}.get(ctx.state.get("feedback_from"), "別モデルレビューからの修正指摘")
            lines.extend(["", f"# {source}", review_feedback, "", "指摘事項を修正し、検証を通してください。"])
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
        # Checked by other models than these, when the routing chooses
        written_by = list(ctx.state.get("coder_models") or [])
        written_by = [item for item in written_by if item not in detail["models"]] + detail["models"]
        if not ok:
            return NodeResult(
                status="fail",
                state_patch={"coder_result": detail, "coder_models": written_by},
                summary=summary,
                usage=usage,
                error={"code": "coder_failed", "message": summary},
            )
        return NodeResult(status="ok", state_patch={"coder_result": detail, "coder_models": written_by, "review_feedback": "", "restored": {},
                                                    "commit_message": detail["commit_message"] or ctx.state.get("commit_message") or ""}, summary=summary, usage=usage)

    async def verifier(ctx: NodeContext) -> NodeResult:
        target = ModelTarget.from_dict(ctx.config.get("verifier"))
        if target is None:  # not wanted, or a run from before this step existed
            return NodeResult(status="ok", summary="実地確認なし")
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        trial_round = int(ctx.state.get("trial_round") or 0) + 1
        diff_info = await runtime.git_diff_summary(project, max_chars=2000, base=ctx.state.get("base"))
        files = list(diff_info.get("files") or [])
        # From the source project: the copy's may have been changed by the work under test
        steps = await runtime.verify_steps(str(ctx.config["project"]), files)
        shape = {"verdict": "pass・revise・unclear のどれか", "summary": "要約", "issues": ["問題と再現手順"],
                 "tried": [{"what": "試したこと", "result": "実際の結果", "ok": True}]}
        prompt = "\n".join([
            "あなたは実装とは別の、動作確認の担当です。変更されたものを実際に動かして、頼まれたとおりに動くか、壊れないかを確かめてください。",
            "- ファイルは編集しないでください（編集は拒否されます）。直すのは別の担当です。",
            "- まず普通の使い方を確かめ、続けて壊そうとしてください: 空・巨大・異常な入力、途中での中止、同じ操作の繰り返しなど、この変更に合うもの。",
            "- サーバーを動かすときは空いているポートと一時フォルダを使い、起動したものは最後にすべて止めてください。",
            "- 実行していないことを、確かめたと書かないでください。許可や環境の都合で動かせなければ、verdict を unclear にして理由を summary に書いてください。",
            "",
            *(f"# このプロジェクトの確認手順（{path}）\n{text}\n" for path, text in steps),
            f"# 目標\n{ctx.config.get('goal') or ''}",
            "",
            f"# 計画\n{ctx.state.get('plan') or ''}",
            "",
            f"# 変更ファイル一覧\n{diff_info.get('status') or '(変更なし)'}",
            "",
            "最後に、必ず次の JSON 形式で結果を書いてください:",
            f"```json\n{json.dumps(shape, ensure_ascii=False)}\n```",
        ])
        before = await asyncio.to_thread(runtime.state_hash, project)
        turn = await runtime.run_turn(
            project=project,
            target=target,
            prompt=prompt,
            mode="verify",
            fresh_session=True,
            budget=RunBudget.from_dict(ctx.config.get("run_budget")),
            metadata={"workflow_id": ctx.workflow_id, "node_id": "verifier", "step_seq": ctx.step_seq, "attempt": trial_round,
                      "exclude_models": list(ctx.state.get("coder_models") or [])},
        )
        changed = ""
        if await asyncio.to_thread(runtime.state_hash, project) != before:
            now = (await runtime.git_diff_summary(project, max_chars=2000, base=ctx.state.get("base"))).get("files") or []
            names = "、".join([path for path in now if path not in files][:10])
            changed = f"確認中にファイルが変わりました（{names or '変更済みのファイル'}）"
        if turn.status == "complete":
            trial = parse_trial(turn.text, turn.commands, changed)
        else:
            # The work itself is done: the user decides without this check instead of losing the run
            message = str((turn.error or {}).get("message") or turn.status)
            trial = {**parse_trial("", turn.commands, changed), "summary": "", "reason": f"確認を最後まで実行できませんでした: {message}"}
        trial["steps"] = [path for path, _text in steps]
        failed = trial["verdict"] == "revise"
        patch: dict[str, Any] = {"trial": trial, "trial_round": trial_round}
        if failed:
            found = trial["issues"] or [f"{item['what']}: {item['result']}" for item in trial["tried"] if not item["ok"]] or [trial["summary"]]
            patch.update(review_feedback="\n".join(f"- {item}" for item in found), feedback_from="verifier")
        note = trial["reason"] or trial["summary"]
        return NodeResult(status="ok", state_patch=patch, summary=f"実地確認（第{trial_round}回）: {TRIAL_TEXT[trial['verdict']]} · {note[:120]}", usage=turn.usage)

    async def evaluator(ctx: NodeContext) -> NodeResult:
        project = str(ctx.state.get("work_project") or ctx.config["project"])
        target = _target_for(ctx.config, "evaluator", fallback="coder")
        diff_info = await runtime.git_diff_summary(project, max_chars=24_000, base=ctx.state.get("base"))
        review_round = int(ctx.state.get("review_round") or 0) + 1
        rubric_path = str(ctx.config.get("rubric_path") or "").strip()
        trial = ctx.state.get("trial") or {}
        # From the source project: the copy's may have been changed by the work under review
        rubric = await runtime.read_text(str(ctx.config["project"]), rubric_path) if rubric_path else None
        parts = REVIEW_PARTS if ctx.config.get("review_parts") else (("", tuple(CRITERIA)),)
        if rubric:
            parts = ((parts[0][0], (*parts[0][1], RUBRIC)), *parts[1:])

        def prompt_for(name: str, wanted: tuple[str, ...]) -> str:
            shape = {"criteria": [{"id": item, "verdict": "pass または revise", "evidence": "根拠（ファイル:行）"} for item in wanted],
                     "summary": "要約", "issues": ["直すべき点"]}
            return "\n".join([
                "あなたは独立したコードレビュー担当（Evaluator）です。ファイルは変更せず、以下の目標・計画・Git 差分を厳密に採点してください。",
                *([f"今回の担当は「{name}」だけです。ほかの観点は別の担当が見ます。"] if name else []),
                "",
                "# 採点基準",
                *(f"- {item}: {CRITERIA.get(item) or 'プロジェクトのレビュー基準を満たす（下に全文）'}" for item in wanted),
                "",
                "基準ごとに pass か revise を付け、根拠を書いてください。確かめられない基準を pass にしないでください。",
                "必ず次の JSON 形式だけを返してください:",
                f"```json\n{json.dumps(shape, ensure_ascii=False)}\n```",
                "",
                *([f"# プロジェクトのレビュー基準（{rubric_path}）\n{rubric}", ""] if RUBRIC in wanted else []),
                f"# 目標\n{ctx.config.get('goal') or ''}",
                "",
                f"# 計画\n{ctx.state.get('plan') or ''}",
                "",
                *([f"# 実地確認の結果\n{TRIAL_TEXT[trial['verdict']]}: {trial['summary']} {trial['reason']}",
                   *(f"- {item['what']}: {item['result']}" for item in trial["tried"]), ""] if trial else []),
                f"# 変更ファイル一覧\n{diff_info.get('status') or '(変更なし)'}",
                "",
                f"# Git 差分抜粋\n```diff\n{diff_info.get('diff') or ''}\n```",
            ])

        together = asyncio.Semaphore(max(1, max_parallel_ceiling))

        async def review(name: str, wanted: tuple[str, ...]) -> TurnOutcome:
            async with together:
                return await runtime.run_turn(
                    project=project,
                    target=target,
                    prompt=prompt_for(name, wanted),
                    mode="chat",
                    fresh_session=True,
                    budget=RunBudget.from_dict(ctx.config.get("run_budget")),
                    metadata={"workflow_id": ctx.workflow_id, "node_id": "evaluator", "step_seq": ctx.step_seq,
                              "review_round": review_round, "part": name or None,
                              "exclude_models": list(ctx.state.get("coder_models") or [])},
                )

        reviews = await asyncio.gather(*(review(name, wanted) for name, wanted in parts))
        usage: dict[str, Any] = {}
        for turn in reviews:
            add_usage(usage, turn.usage)
        failed = next((turn for turn in reviews if turn.status != "complete"), None)
        if failed is not None:
            return NodeResult(
                status="fail",
                summary="レビュー実行に失敗しました",
                usage=usage,
                error=failed.error or {"code": "evaluator_failed", "message": "レビュー実行に失敗しました"},
            )
        judged = [(name, parse_evaluator_verdict(turn.text, wanted)) for (name, wanted), turn in zip(parts, reviews, strict=True)]
        parsed = merge_reviews(judged) if len(judged) > 1 else judged[0][1]
        if rubric_path and not rubric:
            missing = {"id": RUBRIC, "verdict": "unclear", "evidence": f"{rubric_path} を読めませんでした"}
            parsed = _judged([*(parsed.get("criteria") or []), missing], parsed["summary"], parsed["issues"], refused=parsed["verdict"] == "revise")
        feedback = "\n".join(f"- {issue}" for issue in parsed["issues"]) if parsed["issues"] else parsed["summary"]
        return NodeResult(
            status="ok",
            state_patch={
                "review_round": review_round,
                "evaluation": parsed,
                "review_feedback": feedback if parsed["verdict"] == "revise" else "",
                "feedback_from": "evaluator",
                "diff_summary": diff_info,
            },
            summary=f"評価（第{review_round}回）: {verdict_text(parsed)} · {parsed['summary'][:120]}",
            usage=usage,
        )

    async def finish_gate(ctx: NodeContext) -> NodeResult:
        if ctx.resume_input is None:
            evaluation = ctx.state.get("evaluation") or {}
            diff_info = ctx.state.get("diff_summary") or {}
            trial = ctx.state.get("trial") or {}
            stopped = ("実地確認で問題が見つかりました" if trial.get("verdict") == "revise"
                       else f"実地確認で確かめられませんでした（{trial.get('reason') or '結果なし'}）" if ctx.config.get("verifier") and trial.get("verdict") != "pass"
                       else "レビューが修正を求めています" if evaluation.get("verdict") != "pass"
                       else "レビューで確認できない基準があります" if evaluation.get("unclear") and evaluation.get("criteria")
                       else "レビューの結果を読み取れませんでした" if evaluation.get("unclear")
                       else "変更されたファイルがありません" if not diff_info.get("files") else "")
            stopped = _turned_back(ctx) or stopped
            if _automatic(ctx) and not stopped:
                return NodeResult(status="ok", state_patch={"finish_decision": "approve"}, summary="実地確認とレビューに合格したため、自動で承認しました" if trial else "レビューに合格したため、自動で承認しました")
            preview = "\n\n".join(
                part
                for part in (
                    f"作業フォルダ: {ctx.state.get('work_project') or ctx.config['project']}",
                    f"実地確認: {TRIAL_TEXT[trial['verdict']]} — {' '.join(filter(None, (trial['summary'], trial['reason'])))}" if trial else "",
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
                    prompt=f"自動では承認しませんでした: {stopped}。" if _automatic(ctx) else _finish_question(ctx),
                    preview=preview[:4000],
                    options=("approve", "revise", "reject"),
                ),
            )
        decision = str(ctx.resume_input.get("decision") or "approve")
        comment = str(ctx.resume_input.get("comment") or "").strip()
        patch: dict[str, Any] = {"finish_decision": decision}
        if decision == "revise":
            patch.update(review_feedback=comment or "人間からの追加修正依頼", feedback_from="user")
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

    def after_verifier(state: dict[str, Any]) -> str:
        cap = max(1, min(int(state.get("max_review_rounds") or 2), max_review_rounds))
        if (state.get("trial") or {}).get("verdict") == "revise" and int(state.get("trial_round") or 0) < cap:
            return "coder"
        return "evaluator"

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
        return "commit" if state.get("finish_decision") == "approve" else END

    return GraphSpec(
        kind="plan-code-review",
        entry="planner",
        nodes={
            "planner": NodeSpec("planner", "agent_turn", planner),
            "plan_gate": NodeSpec("plan_gate", "human_gate", plan_gate),
            "worktree": NodeSpec("worktree", "worktree_create", worktree),
            "coder": NodeSpec("coder", "verify_loop", coder),
            "verifier": NodeSpec("verifier", "agent_turn", verifier),
            "evaluator": NodeSpec("evaluator", "evaluator", evaluator),
            "finish_gate": NodeSpec("finish_gate", "human_gate", finish_gate),
            "commit": _commit_node(runtime),
        },
        edges={
            "planner": lambda _s: "plan_gate",
            "plan_gate": after_plan_gate,
            "worktree": lambda _s: "coder",
            "coder": lambda _s: "verifier",
            "verifier": after_verifier,
            "evaluator": after_evaluator,
            "finish_gate": after_finish_gate,
            "commit": lambda _s: END,
        },
        max_steps=60,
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
        # In one folder the work goes one by one: a check must not run on what another one is halfway through
        limit = max(1, min(requested_parallel, max_parallel_ceiling)) if use_worktree else 1
        sem = asyncio.Semaphore(limit)
        broken = False

        async def run_one(idx: int, task_text: str) -> dict[str, Any]:
            nonlocal broken
            async with sem:
                if broken:  # its leftovers would fail the check of everything that follows
                    return {"index": idx + 1, "task": task_text, "project": source, "worktree": None, "ok": False, "usage": {}, "detail": {},
                            "summary": "前の作業が失敗したため、始めていません", "changed_files": [], "status_text": ""}
                work_project = source
                wt_info = None
                if use_worktree:
                    wt_info = await runtime.create_worktree(source, f"{idx + 1}. {task_text.splitlines()[0][:80]}")
                    work_project = wt_info["project"]
                before = await runtime.baseline(work_project, ctx.workflow_id)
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
                diff_info = await runtime.git_diff_summary(work_project, max_chars=2000, base=before.get("base"))
                broken = not ok and not use_worktree
                return {
                    **before,
                    "commit_message": detail["commit_message"],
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
        total_usage: dict[str, Any] = {}
        for item in results:
            add_usage(total_usage, item.get("usage"))
        succeeded = sum(1 for item in results if item["ok"])
        return NodeResult(
            status="ok",
            state_patch={"fanout_results": results, **({} if use_worktree else {"work_project": source})},
            summary=f"{succeeded}/{len(results)} 件成功（{f'同時上限 {limit}' if use_worktree else '順番に実行'}）",
            usage=total_usage,
        )

    async def aggregate(ctx: NodeContext) -> NodeResult:
        results: list[dict[str, Any]] = list(ctx.state.get("fanout_results") or [])
        owners: dict[str, list[int]] = {}
        for item in results:
            for path in item.get("changed_files") or []:
                owners.setdefault(path, []).append(int(item["index"]))
        overlapping = {path: idxs for path, idxs in owners.items() if len(idxs) > 1 and any(item.get("worktree") for item in results)}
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
        stopped = _turned_back(ctx) or stopped
        if ctx.resume_input is None and _automatic(ctx) and not stopped:
            return NodeResult(status="ok", state_patch={"finish_decision": "approve"}, summary="すべて成功し、変更の重なりもないため、自動で承認しました")
        if ctx.resume_input is None:
            return NodeResult(
                status="wait_human",
                summary="結果の確認待ち",
                gate=GateSpec(
                    node_id="finish_gate",
                    title="作業の結果確認",
                    prompt=f"自動では承認しませんでした: {stopped}。" if _automatic(ctx) else _finish_question(ctx),
                    preview=str(ctx.state.get("aggregate_report") or "")[:40_000],
                    options=("approve", "reject"),
                ),
            )
        decision = str(ctx.resume_input.get("decision") or "approve")
        return NodeResult(
            status="ok",
            state_patch={"finish_decision": decision},
            summary="最終確認が完了しました" if decision == "approve" else "却下して終了しました",
        )

    return GraphSpec(
        kind="parallel-fanout",
        entry="fanout",
        nodes={
            "fanout": NodeSpec("fanout", "parallel_map", fanout),
            "aggregate": NodeSpec("aggregate", "script", aggregate),
            "finish_gate": NodeSpec("finish_gate", "human_gate", finish_gate),
            "commit": _commit_node(runtime),
        },
        edges={
            "fanout": lambda _s: "aggregate",
            "aggregate": lambda _s: "finish_gate",
            "finish_gate": lambda state: "commit" if state.get("finish_decision") == "approve" else END,
            "commit": lambda _s: END,
        },
        max_steps=10,
    )


# --- Preset 4: research (orchestrator and workers, read-only) --------------------------------------------

MAX_ANGLES = 5


def parse_angles(text: str) -> list[dict[str, str]]:
    for obj in _json_objects(text):
        angles = []
        for item in obj.get("angles") if isinstance(obj.get("angles"), list) else []:
            title = str(item.get("title") or "").strip() if isinstance(item, dict) else ""
            question = str(item.get("question") or "").strip() if isinstance(item, dict) else ""
            if title or question:
                angles.append({"title": (title or question).splitlines()[0][:80], "question": (question or title)[:4000]})
        if angles:
            return angles[:MAX_ANGLES]
    return []


def build_research_graph(runtime: WorkflowRuntime, *, max_parallel_ceiling: int = 3) -> GraphSpec:
    async def ask(ctx: NodeContext, target: ModelTarget, prompt: str, **about: Any) -> TurnOutcome:
        return await runtime.run_turn(
            project=str(ctx.config["project"]),
            target=target,
            prompt=prompt,
            mode="chat",  # reads at most
            fresh_session=True,
            budget=RunBudget.from_dict(ctx.config.get("run_budget")),
            metadata={"workflow_id": ctx.workflow_id, "node_id": ctx.node_id, "step_seq": ctx.step_seq, **about},
        )

    async def split(ctx: NodeContext) -> NodeResult:
        shape = {"angles": [{"title": "短い名前", "question": "この項目で答えを出す問いと、見るべき場所"}]}
        prompt = "\n".join([
            "あなたは調査の取りまとめ役です。次の問いを、別々の担当が互いを待たずに調べられる 3〜5 件の項目に分けてください。",
            "- 項目どうしが重ならず、合わせると問い全体に答えられるようにしてください。",
            "- 担当は互いの項目も、この会話も見られません。question だけで何を調べるか分かるように書いてください。",
            "- まだ答えは書かないでください。",
            "必ず次の JSON 形式だけを返してください:",
            f"```json\n{json.dumps(shape, ensure_ascii=False)}\n```",
            "",
            f"# 問い\n{ctx.config.get('goal') or ''}",
        ])
        usage: dict[str, Any] = {}
        for attempt in (1, 2):
            turn = await ask(ctx, _target_for(ctx.config, "planner"), prompt, attempt=attempt)
            add_usage(usage, turn.usage)
            if turn.status != "complete":
                return NodeResult(status="fail", summary="分担を決められませんでした", usage=usage,
                                  error=turn.error or {"code": "split_failed", "message": "分担を決められませんでした"})
            if angles := parse_angles(turn.text):
                titles = "、".join(item["title"] for item in angles)
                return NodeResult(status="ok", state_patch={"angles": angles}, summary=f"{len(angles)}件に分けました: {titles}", usage=usage)
        return NodeResult(status="fail", summary="分担を読み取れませんでした（2回試しました）", usage=usage,
                          error={"code": "split_unreadable", "message": "分担を読み取れませんでした。別のモデルか、別の書き方で試してください"})

    async def research(ctx: NodeContext) -> NodeResult:
        angles = list(ctx.state.get("angles") or [])
        together = asyncio.Semaphore(max(1, max_parallel_ceiling))

        async def one(number: int, angle: dict[str, str]) -> TurnOutcome:
            async with together:
                return await ask(ctx, _target_for(ctx.config, "coder"), "\n".join([
                    "あなたは調査の担当の1人です。次の項目だけを調べてください。ファイルの変更はしません。",
                    "返答は、取りまとめ役が読む要約だけにしてください（目安は 800 文字まで）:",
                    "- 結論",
                    "- 根拠（ファイル:行、または出典。確かめたことと推測を分ける）",
                    "- 分からなかったこと",
                    "",
                    f"# 項目\n{angle['title']}\n{angle['question']}",
                    "",
                    f"# 全体の問い（参考）\n{ctx.config.get('goal') or ''}",
                ]), part=f"{number}. {angle['title']}")

        turns = await asyncio.gather(*(one(number, angle) for number, angle in enumerate(angles, 1)))
        usage: dict[str, Any] = {}
        findings = []
        for angle, turn in zip(angles, turns, strict=True):
            add_usage(usage, turn.usage)
            ok = turn.status == "complete" and bool(turn.text.strip())
            why = str((turn.error or {}).get("message") or "返答が空でした")
            findings.append({"title": angle["title"], "ok": ok, "text": turn.text.strip()[:8000] if ok else "", "error": "" if ok else why})
        good = sum(1 for item in findings if item["ok"])
        if not good:
            return NodeResult(status="fail", state_patch={"findings": findings}, summary="どの項目も調べられませんでした", usage=usage,
                              error={"code": "research_failed", "message": f"どの項目も調べられませんでした: {findings[0]['error'] if findings else ''}"})
        return NodeResult(status="ok", state_patch={"findings": findings}, summary=f"{len(findings)}件のうち{good}件を調べました", usage=usage)

    async def synthesis(ctx: NodeContext) -> NodeResult:
        findings = list(ctx.state.get("findings") or [])
        missing = [item for item in findings if not item["ok"]]
        turn = await ask(ctx, _target_for(ctx.config, "planner"), "\n".join([
            "あなたは調査の取りまとめ役です。担当者の報告をもとに、問いへの答えを Markdown の報告にまとめてください。",
            "- 最初に結論を書き、続けて根拠を書いてください。根拠の場所（ファイル:行、出典）は残してください。",
            "- 報告どうしが食い違うときは、隠さずに両方を示してください。報告にないことを、確かめたように書かないでください。",
            "- 最後に、分からなかったことと、次に確かめるとよいことを書いてください。",
            "",
            f"# 問い\n{ctx.config.get('goal') or ''}",
            *(f"\n# 報告: {item['title']}\n{item['text']}" for item in findings if item["ok"]),
            *(["", "# 調べられなかった項目（報告にも明記すること）", *(f"- {item['title']}" for item in missing)] if missing else []),
        ]))
        report = turn.text.strip()
        if turn.status != "complete" or not report:
            return NodeResult(status="fail", summary="報告をまとめられませんでした", usage=turn.usage,
                              error=turn.error or {"code": "synthesis_failed", "message": "まとめの返答が空でした。各項目の調査結果は残っています"})
        return NodeResult(status="ok", state_patch={"report": report}, summary="報告をまとめました" + (f"（{len(missing)}件は調べられませんでした）" if missing else ""), usage=turn.usage)

    return GraphSpec(
        kind="research",
        entry="split",
        nodes={
            "split": NodeSpec("split", "agent_turn", split),
            "research": NodeSpec("research", "parallel_map", research),
            "synthesis": NodeSpec("synthesis", "agent_turn", synthesis),
        },
        edges={"split": lambda _s: "research", "research": lambda _s: "synthesis", "synthesis": lambda _s: END},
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
        return build_plan_code_review_graph(
            runtime,
            global_max_attempts=global_max_attempts,
            max_parallel_ceiling=max_parallel_ceiling,
        )
    if kind == "parallel-fanout":
        return build_parallel_fanout_graph(
            runtime,
            global_max_attempts=global_max_attempts,
            max_parallel_ceiling=max_parallel_ceiling,
        )
    if kind == "research":
        return build_research_graph(runtime, max_parallel_ceiling=max_parallel_ceiling)
    raise ValueError(f"未知のワークフロー種別です: {kind}")

"""Layer 2 (Loop): CLI-agnostic Verify-Fix loop with circuit breaker, and Fresh-Context checklist loop."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .harness import RunBudget, VerifyContract, VerifyResult, git_state_hash


@dataclass(frozen=True)
class TurnOutcome:
    """Normalized outcome of a single agent/model turn, independent of CLI or provider."""

    status: str  # complete | error | cancelled
    text: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    run_id: str | None = None
    changed_files: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)  # what really ran, by the record rather than the reply
    proposal: str = ""  # a plan the agent put somewhere other than its reply


@dataclass(frozen=True)
class LoopBudget:
    """Safety ceilings for an autonomous Verify-Fix loop."""

    max_attempts: int = 3
    max_total_seconds: float | None = None
    max_total_tokens: int | None = None
    # Stop when the same failed state/error repeats this many consecutive times (1 => stop on 2nd identical failure).
    max_stagnant_attempts: int = 1
    run_budget: RunBudget | None = None

    def normalized(self, global_max_attempts: int = 5) -> LoopBudget:
        ceiling = max(1, global_max_attempts)
        attempts = max(1, min(int(self.max_attempts), ceiling))
        stagnant = max(1, int(self.max_stagnant_attempts))
        return LoopBudget(
            max_attempts=attempts,
            max_total_seconds=float(self.max_total_seconds) if self.max_total_seconds and self.max_total_seconds > 0 else None,
            max_total_tokens=int(self.max_total_tokens) if self.max_total_tokens and self.max_total_tokens > 0 else None,
            max_stagnant_attempts=stagnant,
            run_budget=self.run_budget.normalized() if self.run_budget and self.run_budget.active() else None,
        )


@dataclass(frozen=True)
class VerifyAttempt:
    attempt: int
    prompt: str
    turn: TurnOutcome
    verify: VerifyResult | None
    state_hash_before: str
    state_hash_after: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt": self.attempt,
            "turn_status": self.turn.status,
            "turn_run_id": self.turn.run_id,
            "turn_error": self.turn.error,
            "verify": self.verify.to_dict() if self.verify else None,
            "state_hash_before": self.state_hash_before,
            "state_hash_after": self.state_hash_after,
        }


@dataclass(frozen=True)
class LoopEvent:
    kind: str  # attempt_started | turn_finished | verify_finished | circuit_open | loop_finished
    attempt: int
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LoopResult:
    status: str  # passed | exhausted | circuit_open | budget_exceeded | turn_failed | cancelled
    reason: str
    attempts: list[VerifyAttempt]
    total_usage: dict[str, int]
    elapsed_seconds: float

    @property
    def ok(self) -> bool:
        return self.status == "passed"

    @property
    def last_verify(self) -> VerifyResult | None:
        return self.attempts[-1].verify if self.attempts else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "ok": self.ok,
            "reason": self.reason,
            "attempts": [item.to_dict() for item in self.attempts],
            "total_usage": dict(self.total_usage),
            "elapsed_seconds": round(self.elapsed_seconds, 2),
        }


TurnRunner = Callable[[str, bool, dict[str, Any]], Awaitable[TurnOutcome]]
VerifyRunner = Callable[[str | None], Awaitable[VerifyResult]]
EventSink = Callable[[LoopEvent], Awaitable[None] | None]


def _accumulate_usage(total: dict[str, int], usage: dict[str, Any] | None) -> None:
    if not usage:
        return
    for key in ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "reasoningTokens"):
        raw = usage.get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            total[key] = total.get(key, 0) + int(raw)


def _spent_tokens(total: dict[str, int]) -> int:
    return total.get("inputTokens", 0) + total.get("outputTokens", 0)


async def _emit(sink: EventSink | None, event: LoopEvent) -> None:
    if sink is None:
        return
    maybe = sink(event)
    if asyncio.iscoroutine(maybe):
        await maybe


def build_retry_prompt(
    contract: VerifyContract,
    verify: VerifyResult,
    attempt: int,
    max_attempts: int,
    *,
    extra_guidance: str = "",
) -> str:
    """Build a compact follow-up prompt containing only the deterministic failure excerpt."""
    status_label = "タイムアウト" if verify.timed_out else f"終了コード {verify.exit_code}"
    excerpt = (verify.error_excerpt or verify.output or "(出力なし)").strip()
    if len(excerpt) > 6000:
        excerpt = excerpt[-6000:]
    lines = [
        f"自動検証コマンド `{contract.command}` が失敗しました（{status_label}・試行 {attempt}/{max_attempts}）。",
        "下の失敗抜粋だけをもとに原因を修正してください。テストを消したり検証を緩めたりしないでください。",
        "修正できない場合は、原因と止めた理由を簡潔に報告してください。",
    ]
    if extra_guidance.strip():
        lines.append(extra_guidance.strip())
    lines.extend(["", "```text", excerpt, "```"])
    return "\n".join(lines)


async def run_verify_fix_loop(
    initial_prompt: str,
    contract: VerifyContract,
    run_turn: TurnRunner,
    verify_fn: VerifyRunner,
    *,
    cwd: Path | None = None,
    state_hash_fn: Callable[[], str] | None = None,
    budget: LoopBudget | None = None,
    global_max_attempts: int = 5,
    fresh_first_turn: bool = False,
    on_event: EventSink | None = None,
    metadata: dict[str, Any] | None = None,
) -> LoopResult:
    """Execute an agent turn followed by deterministic verification, retrying on failure within strict bounds."""
    cfg = (budget or LoopBudget()).normalized(global_max_attempts=global_max_attempts)
    started = time.monotonic()
    total_usage: dict[str, int] = {}
    attempts: list[VerifyAttempt] = []
    cached_ok_hash: str | None = None
    last_failure_sig: tuple[str, str] | None = None
    stagnant_count = 0
    prompt = initial_prompt
    base_meta = dict(metadata or {})

    def read_state_hash() -> str:
        if state_hash_fn is not None:
            return state_hash_fn()
        if cwd is not None:
            return git_state_hash(cwd)
        return ""

    for attempt in range(1, cfg.max_attempts + 1):
        elapsed = time.monotonic() - started
        if cfg.max_total_seconds is not None and elapsed >= cfg.max_total_seconds:
            reason = f"ループ全体の実行時間上限（{cfg.max_total_seconds:.0f}秒）を超過しました"
            result = LoopResult("budget_exceeded", reason, attempts, total_usage, elapsed)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result
        if cfg.max_total_tokens is not None and _spent_tokens(total_usage) >= cfg.max_total_tokens:
            reason = f"ループ全体のトークン上限（{cfg.max_total_tokens}）を超過しました"
            result = LoopResult("budget_exceeded", reason, attempts, total_usage, elapsed)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        state_before = read_state_hash()
        fresh = fresh_first_turn if attempt == 1 else False
        await _emit(on_event, LoopEvent("attempt_started", attempt, {"fresh_session": fresh, "state_hash": state_before}))

        turn = await run_turn(prompt, fresh, {**base_meta, "attempt": attempt, "max_attempts": cfg.max_attempts})
        _accumulate_usage(total_usage, turn.usage)
        state_after = read_state_hash()
        await _emit(on_event, LoopEvent("turn_finished", attempt, {"status": turn.status, "run_id": turn.run_id}))

        if turn.status == "cancelled":
            attempts.append(VerifyAttempt(attempt, prompt, turn, None, state_before, state_after))
            result = LoopResult("cancelled", "ユーザーによりキャンセルされました", attempts, total_usage, time.monotonic() - started)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        if turn.status != "complete":
            attempts.append(VerifyAttempt(attempt, prompt, turn, None, state_before, state_after))
            err_code = (turn.error or {}).get("code")
            err_msg = (turn.error or {}).get("message") or "エージェントの実行が失敗しました"
            loop_status = "budget_exceeded" if err_code == "budget_exceeded" else "turn_failed"
            result = LoopResult(loop_status, str(err_msg), attempts, total_usage, time.monotonic() - started)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        # If a subsequent attempt made zero file edits after an earlier failure, open the circuit immediately
        # without burning another verification run or retry turn.
        if attempt > 1 and state_before and state_after and state_after == state_before:
            stagnant_count += 1
            if stagnant_count >= cfg.max_stagnant_attempts:
                attempts.append(VerifyAttempt(attempt, prompt, turn, None, state_before, state_after))
                reason = "前回の失敗からファイル変更がなかったため、空転防止のため停止しました"
                await _emit(on_event, LoopEvent("circuit_open", attempt, {"reason": reason, "state_hash": state_after}))
                result = LoopResult("circuit_open", reason, attempts, total_usage, time.monotonic() - started)
                await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
                return result

        verify = await verify_fn(cached_ok_hash)
        attempts.append(VerifyAttempt(attempt, prompt, turn, verify, state_before, state_after))
        await _emit(on_event, LoopEvent("verify_finished", attempt, verify.to_dict()))

        if verify.ok:
            cached_ok_hash = verify.state_hash or state_after
            result = LoopResult(
                "passed",
                f"自動検証（{contract.command}）に合格しました（試行 {attempt}/{cfg.max_attempts}）",
                attempts,
                total_usage,
                time.monotonic() - started,
            )
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        sig = (verify.state_hash or state_after, verify.error_hash)
        if last_failure_sig is not None and sig == last_failure_sig and any(sig):
            stagnant_count += 1
        else:
            stagnant_count = 0
        last_failure_sig = sig

        if stagnant_count >= cfg.max_stagnant_attempts:
            reason = "同じ状態とエラーが繰り返されたため、サーキットブレーカーにより停止しました"
            await _emit(on_event, LoopEvent("circuit_open", attempt, {"reason": reason, "error_hash": verify.error_hash}))
            result = LoopResult("circuit_open", reason, attempts, total_usage, time.monotonic() - started)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        elapsed_after = time.monotonic() - started
        if cfg.max_total_seconds is not None and elapsed_after >= cfg.max_total_seconds:
            reason = f"ループ全体の実行時間上限（{cfg.max_total_seconds:.0f}秒）を超過しました"
            result = LoopResult("budget_exceeded", reason, attempts, total_usage, elapsed_after)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result
        if cfg.max_total_tokens is not None and _spent_tokens(total_usage) >= cfg.max_total_tokens:
            reason = f"ループ全体のトークン上限（{cfg.max_total_tokens}）を超過しました"
            result = LoopResult("budget_exceeded", reason, attempts, total_usage, elapsed_after)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        if attempt >= cfg.max_attempts:
            reason = f"最大試行回数（{cfg.max_attempts}回）に達しましたが自動検証が通りませんでした"
            result = LoopResult("exhausted", reason, attempts, total_usage, elapsed_after)
            await _emit(on_event, LoopEvent("loop_finished", attempt, result.to_dict()))
            return result

        prompt = build_retry_prompt(contract, verify, attempt, cfg.max_attempts)

    # Unreachable because the loop returns on attempt == cfg.max_attempts, kept for static typing.
    return LoopResult("exhausted", "試行回数上限に達しました", attempts, total_usage, time.monotonic() - started)


# --- Fresh-Context Checklist Loop (Shift-Work Pattern) ---------------------------------------------------


@dataclass
class ChecklistItem:
    id: str
    title: str
    acceptance: str = ""
    done: bool = False
    summary: str = ""
    attempts: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "acceptance": self.acceptance,
            "done": self.done,
            "summary": self.summary,
            "attempts": self.attempts,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChecklistItem:
        return cls(
            id=str(data["id"]),
            title=str(data["title"]),
            acceptance=str(data.get("acceptance") or ""),
            done=bool(data.get("done", False)),
            summary=str(data.get("summary") or ""),
            attempts=int(data.get("attempts") or 0),
        )


@dataclass
class ChecklistProgress:
    """External persistent state for multi-task execution across fresh context windows."""

    goal: str
    items: list[ChecklistItem]
    notes: list[str] = field(default_factory=list)

    def remaining(self) -> list[ChecklistItem]:
        return [item for item in self.items if not item.done]

    def completed(self) -> list[ChecklistItem]:
        return [item for item in self.items if item.done]

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "items": [item.to_dict() for item in self.items],
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChecklistProgress:
        return cls(
            goal=str(data.get("goal") or ""),
            items=[ChecklistItem.from_dict(item) for item in data.get("items") or []],
            notes=[str(note) for note in data.get("notes") or []],
        )


@dataclass(frozen=True)
class ChecklistResult:
    status: str  # complete | failed | cancelled | budget_exceeded
    reason: str
    progress: ChecklistProgress
    completed_ids: list[str]
    failed_item_id: str | None
    total_usage: dict[str, int]
    elapsed_seconds: float

    @property
    def ok(self) -> bool:
        return self.status == "complete"


CheckpointSink = Callable[[ChecklistProgress], Awaitable[None] | None]


def build_checklist_prompt(
    progress: ChecklistProgress,
    item: ChecklistItem,
    *,
    recent_completed: int = 5,
    workspace_summary: str = "",
) -> str:
    """Construct a minimal, high-signal prompt for a fresh context window working on one item."""
    lines = [
        "# 全体目標",
        progress.goal.strip(),
        "",
        f"# 今回担当する項目（{item.id}）",
        f"- 内容: {item.title}",
    ]
    if item.acceptance.strip():
        lines.append(f"- 完了条件: {item.acceptance.strip()}")
    done_items = progress.completed()[-recent_completed:]
    if done_items:
        lines.extend(["", "# 直近の完了済み項目（重複作業を避けるための要約）"])
        for finished in done_items:
            brief = f": {finished.summary}" if finished.summary else ""
            lines.append(f"- [{finished.id}] {finished.title}{brief}")
    if progress.notes:
        lines.extend(["", "# 引き継ぎメモ"])
        for note in progress.notes[-8:]:
            lines.append(f"- {note}")
    if workspace_summary.strip():
        lines.extend(["", "# 現在の作業ツリー概要", workspace_summary.strip()])
    lines.extend([
        "",
        "この1項目だけを確実に完了させ、関係のない変更は加えないでください。",
    ])
    return "\n".join(lines)


async def run_checklist_loop(
    progress: ChecklistProgress,
    run_turn: TurnRunner,
    *,
    contract: VerifyContract | None = None,
    verify_fn: VerifyRunner | None = None,
    cwd: Path | None = None,
    state_hash_fn: Callable[[], str] | None = None,
    item_budget: LoopBudget | None = None,
    global_max_attempts: int = 5,
    workspace_summary_fn: Callable[[], str] | None = None,
    on_checkpoint: CheckpointSink | None = None,
    on_event: EventSink | None = None,
) -> ChecklistResult:
    """Process remaining checklist items one-by-one in fresh context windows with external checkpoints."""
    started = time.monotonic()
    total_usage: dict[str, int] = {}
    completed_ids: list[str] = []

    async def checkpoint() -> None:
        if on_checkpoint is None:
            return
        maybe = on_checkpoint(progress)
        if asyncio.iscoroutine(maybe):
            await maybe

    for item in progress.remaining():
        summary_text = workspace_summary_fn() if workspace_summary_fn is not None else ""
        prompt = build_checklist_prompt(progress, item, workspace_summary=summary_text)
        meta = {"checklist_item_id": item.id, "checklist_item_title": item.title}

        if contract is not None and verify_fn is not None:
            loop_res = await run_verify_fix_loop(
                prompt,
                contract,
                run_turn,
                verify_fn,
                cwd=cwd,
                state_hash_fn=state_hash_fn,
                budget=item_budget,
                global_max_attempts=global_max_attempts,
                fresh_first_turn=True,
                on_event=on_event,
                metadata=meta,
            )
            _accumulate_usage(total_usage, loop_res.total_usage)
            item.attempts += len(loop_res.attempts)
            if not loop_res.ok:
                await checkpoint()
                status = (
                    "cancelled"
                    if loop_res.status == "cancelled"
                    else "budget_exceeded"
                    if loop_res.status == "budget_exceeded"
                    else "failed"
                )
                return ChecklistResult(
                    status=status,
                    reason=f"項目「{item.title}」で停止しました: {loop_res.reason}",
                    progress=progress,
                    completed_ids=completed_ids,
                    failed_item_id=item.id,
                    total_usage=total_usage,
                    elapsed_seconds=time.monotonic() - started,
                )
            last_text = loop_res.attempts[-1].turn.text if loop_res.attempts else ""
            item.done = True
            item.summary = (last_text.strip().splitlines()[0] if last_text.strip() else "完了")[:200]
            completed_ids.append(item.id)
            await checkpoint()
            continue

        turn = await run_turn(prompt, True, meta)
        _accumulate_usage(total_usage, turn.usage)
        item.attempts += 1
        if turn.status != "complete":
            await checkpoint()
            err_code = (turn.error or {}).get("code")
            status = (
                "cancelled"
                if turn.status == "cancelled"
                else "budget_exceeded"
                if err_code == "budget_exceeded"
                else "failed"
            )
            msg = (turn.error or {}).get("message") or f"項目「{item.title}」の実行に失敗しました"
            return ChecklistResult(
                status=status,
                reason=str(msg),
                progress=progress,
                completed_ids=completed_ids,
                failed_item_id=item.id,
                total_usage=total_usage,
                elapsed_seconds=time.monotonic() - started,
            )
        item.done = True
        item.summary = (turn.text.strip().splitlines()[0] if turn.text.strip() else "完了")[:200]
        completed_ids.append(item.id)
        await checkpoint()

    return ChecklistResult(
        status="complete",
        reason=f"全 {len(progress.items)} 項目を完了しました",
        progress=progress,
        completed_ids=completed_ids,
        failed_item_id=None,
        total_usage=total_usage,
        elapsed_seconds=time.monotonic() - started,
    )

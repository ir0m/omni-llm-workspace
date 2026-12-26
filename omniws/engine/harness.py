"""Layer 1 (Harness): deterministic verification contracts, workspace state hashes, and run budgets."""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import scripts_runner
from ..config import Settings
from ..projects import project_path

VERIFY_CONTRACTS_KEY = "project_verify_contracts"
_FALLBACK_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache"})
_FALLBACK_MAX_FILES = 2000
_FALLBACK_MAX_BYTES = 512 * 1024


def _positive_min(a: int | float | None, b: int | float | None) -> int | float | None:
    vals = [v for v in (a, b) if v is not None and v > 0]
    return min(vals) if vals else None


TOKEN_KEYS = ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens", "reasoningTokens")


def add_usage(total: dict[str, Any], usage: dict[str, Any] | None) -> dict[str, Any]:
    """Adds the usage of one more turn, in place: whole tokens, dollars, and whether a part of the dollars is an
    estimate. What says something about a single turn only (context window, model) is left out."""
    for key in TOKEN_KEYS:
        raw = (usage or {}).get(key)
        if isinstance(raw, (int, float)) and raw > 0:
            total[key] = total.get(key, 0) + int(raw)
    cost = (usage or {}).get("costUsd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
        total["costUsd"] = float(total.get("costUsd", 0.0)) + float(cost)
        if (usage or {}).get("costEstimated"):
            total["costEstimated"] = True
    return total


@dataclass(frozen=True)
class BudgetViolation:
    reason: str  # max_seconds | max_tokens | max_cost_usd | max_consecutive_tool_errors
    limit: int | float
    observed: int | float
    message: str

    def to_error_dict(self) -> dict[str, Any]:
        return {
            "code": "budget_exceeded",
            "reason": self.reason,
            "limit": self.limit,
            "observed": self.observed,
            "message": self.message,
        }


class BudgetExceededError(Exception):
    """Raised inside a run or loop when a configured safety ceiling is crossed."""

    def __init__(self, violation: BudgetViolation) -> None:
        self.violation = violation
        super().__init__(violation.message)


@dataclass(frozen=True)
class RunBudget:
    """Upper bounds for a single run. Zero or None means unlimited for that dimension."""

    max_seconds: float | None = None
    max_tokens: int | None = None
    max_consecutive_tool_errors: int | None = None
    max_cost_usd: float | None = None

    def normalized(self) -> RunBudget:
        return RunBudget(
            max_seconds=float(self.max_seconds) if self.max_seconds and self.max_seconds > 0 else None,
            max_tokens=int(self.max_tokens) if self.max_tokens and self.max_tokens > 0 else None,
            max_consecutive_tool_errors=(
                int(self.max_consecutive_tool_errors)
                if self.max_consecutive_tool_errors and self.max_consecutive_tool_errors > 0
                else None
            ),
            max_cost_usd=float(self.max_cost_usd) if self.max_cost_usd and self.max_cost_usd > 0 else None,
        )

    def effective(self, global_max_seconds: int = 0, global_max_tokens: int = 0, global_max_cost_usd: float = 0) -> RunBudget:
        """Clamp against global `.env` ceilings so a request can only be stricter, never looser."""
        norm = self.normalized()
        max_sec = _positive_min(norm.max_seconds, global_max_seconds if global_max_seconds > 0 else None)
        max_tok = _positive_min(norm.max_tokens, global_max_tokens if global_max_tokens > 0 else None)
        return RunBudget(
            max_seconds=float(max_sec) if max_sec is not None else None,
            max_tokens=int(max_tok) if max_tok is not None else None,
            max_consecutive_tool_errors=norm.max_consecutive_tool_errors,
            max_cost_usd=_positive_min(norm.max_cost_usd, global_max_cost_usd),
        )

    def active(self) -> bool:
        norm = self.normalized()
        return any(v is not None for v in (norm.max_seconds, norm.max_tokens, norm.max_consecutive_tool_errors, norm.max_cost_usd))

    def to_dict(self) -> dict[str, Any]:
        norm = self.normalized()
        return {
            "max_seconds": norm.max_seconds,
            "max_tokens": norm.max_tokens,
            "max_consecutive_tool_errors": norm.max_consecutive_tool_errors,
            "max_cost_usd": norm.max_cost_usd,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> RunBudget:
        if not isinstance(data, dict):
            return cls()
        return cls(
            max_seconds=data.get("max_seconds"),
            max_tokens=data.get("max_tokens"),
            max_consecutive_tool_errors=data.get("max_consecutive_tool_errors"),
            max_cost_usd=data.get("max_cost_usd"),
        ).normalized()


@dataclass
class BudgetTracker:
    """Stateful observer that checks elapsed time, token spend, and consecutive tool failures."""

    budget: RunBudget
    started_at: float = field(default_factory=time.monotonic)
    consecutive_tool_errors: int = 0
    _tool_status: dict[str, str] = field(default_factory=dict)

    def remaining_seconds(self, now: float | None = None) -> float | None:
        if self.budget.max_seconds is None:
            return None
        current = time.monotonic() if now is None else now
        return self.budget.max_seconds - (current - self.started_at)

    def check_elapsed(self, now: float | None = None) -> BudgetViolation | None:
        if self.budget.max_seconds is None:
            return None
        current = time.monotonic() if now is None else now
        elapsed = current - self.started_at
        if elapsed >= self.budget.max_seconds:
            return BudgetViolation(
                reason="max_seconds",
                limit=self.budget.max_seconds,
                observed=round(elapsed, 2),
                message=f"実行時間の上限（{self.budget.max_seconds:.0f}秒）を超えたため停止しました",
            )
        return None

    def check_cost(self, spent: float | None, *, starting: bool = False) -> BudgetViolation | None:
        """`starting`: before a turn, when a used-up budget leaves nothing to spend."""
        limit = self.budget.max_cost_usd
        if limit is None or not spent or (spent < limit if starting else spent <= limit):
            return None
        return BudgetViolation(
            reason="max_cost_usd",
            limit=limit,
            observed=round(spent, 6),
            message=f"費用（${spent:.4f}）が上限（${limit:g}）に達したため停止しました",
        )

    def observe_update(
        self,
        update: dict[str, Any],
        usage: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> BudgetViolation | None:
        elapsed_violation = self.check_elapsed(now=now)
        if elapsed_violation is not None:
            return elapsed_violation

        kind = update.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update") and self.budget.max_consecutive_tool_errors is not None:
            call_id = str(update.get("toolCallId") or "")
            status = update.get("status")
            if call_id and status in ("completed", "failed"):
                prev = self._tool_status.get(call_id)
                if prev != status:
                    self._tool_status[call_id] = status
                    if status == "failed":
                        self.consecutive_tool_errors += 1
                    elif status == "completed":
                        self.consecutive_tool_errors = 0
            if self.consecutive_tool_errors >= self.budget.max_consecutive_tool_errors:
                return BudgetViolation(
                    reason="max_consecutive_tool_errors",
                    limit=self.budget.max_consecutive_tool_errors,
                    observed=self.consecutive_tool_errors,
                    message=(
                        f"ツールの連続失敗回数が上限（{self.budget.max_consecutive_tool_errors}回）"
                        "に達したため停止しました"
                    ),
                )

        if self.budget.max_tokens is not None and usage:
            total_tokens = int(usage.get("inputTokens") or 0) + int(usage.get("outputTokens") or 0)
            if total_tokens > self.budget.max_tokens:
                return BudgetViolation(
                    reason="max_tokens",
                    limit=self.budget.max_tokens,
                    observed=total_tokens,
                    message=(
                        f"トークン使用量（{total_tokens}）が上限（{self.budget.max_tokens}）"
                        "を超えたため停止しました"
                    ),
                )
        return self.check_cost((usage or {}).get("costUsd"))


@dataclass(frozen=True)
class VerifyContract:
    """Deterministic verification contract attached to a project or loop."""

    command: str
    timeout: int = scripts_runner.DEFAULT_TIMEOUT
    rubric_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command.strip(),
            "timeout": max(5, min(int(self.timeout), scripts_runner.MAX_TIMEOUT)),
            "rubric_path": self.rubric_path.strip() if self.rubric_path else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifyContract:
        cmd = str(data.get("command") or "").strip()
        if not cmd:
            raise ValueError("verify command must not be empty")
        timeout = int(data.get("timeout") or scripts_runner.DEFAULT_TIMEOUT)
        rubric = data.get("rubric_path")
        return cls(
            command=cmd,
            timeout=max(5, min(timeout, scripts_runner.MAX_TIMEOUT)),
            rubric_path=str(rubric).strip() if rubric else None,
        )


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    exit_code: int
    timed_out: bool
    duration: float
    output: str
    error_excerpt: str
    state_hash: str
    error_hash: str
    skipped_cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "duration": self.duration,
            "error_excerpt": self.error_excerpt,
            "output": self.output[-6000:],
            "state_hash": self.state_hash,
            "error_hash": self.error_hash,
            "skipped_cached": self.skipped_cached,
        }


def suggest_verify_contract(root: Path) -> VerifyContract | None:
    """Suggest a deterministic verification command from common project conventions (read-only)."""
    check_script = root / "scripts" / "check"
    if check_script.is_file() and not check_script.is_symlink() and os.access(check_script, os.X_OK):
        return VerifyContract(command="./scripts/check", timeout=180)
    makefile = root / "Makefile"
    if makefile.is_file() and not makefile.is_symlink():
        try:
            lines = makefile.read_text(encoding="utf-8", errors="replace").splitlines()[:400]
            targets = {m.group(1) for line in lines if (m := scripts_runner.MAKE_TARGET.match(line))}
            for candidate in ("check", "test"):
                if candidate in targets:
                    return VerifyContract(command=f"make {candidate}", timeout=120)
        except OSError:
            pass
    if (root / "pyproject.toml").is_file() and (root / "tests").is_dir():
        return VerifyContract(command="pytest -q", timeout=120)
    return None


def _run_git(cwd: Path, *args: str) -> bytes | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def git_state_hash(cwd: Path) -> str:
    """Deterministic hash of workspace state (HEAD + diff + untracked non-ignored files).

    Falls back to hashing regular files under `cwd` when the directory is not a Git repository.
    """
    hasher = hashlib.sha256()
    head = _run_git(cwd, "rev-parse", "HEAD")
    is_git = _run_git(cwd, "rev-parse", "--is-inside-work-tree")
    if is_git is not None and is_git.strip() == b"true":
        hasher.update(b"git\0")
        hasher.update((head or b"UNBORN").strip() + b"\0")
        if head is not None:
            diff = _run_git(cwd, "diff", "HEAD", "--binary")
        else:
            diff = _run_git(cwd, "diff", "--cached", "--binary")
        hasher.update(diff or b"")
        hasher.update(b"\0untracked\0")
        untracked = _run_git(cwd, "ls-files", "--others", "--exclude-standard", "-z") or b""
        for raw_rel in sorted(p for p in untracked.split(b"\0") if p):
            rel = raw_rel.decode("utf-8", errors="surrogateescape")
            hasher.update(raw_rel + b"\0")
            target = cwd / rel
            try:
                if target.is_symlink():
                    hasher.update(b"L:" + os.readlink(target).encode("utf-8", errors="surrogateescape") + b"\0")
                elif target.is_file():
                    with target.open("rb") as fh:
                        while chunk := fh.read(65536):
                            hasher.update(chunk)
                    hasher.update(b"\0")
            except OSError:
                hasher.update(b"ERR\0")
        return hasher.hexdigest()

    # Non-git fallback: bounded scan of regular files
    hasher.update(b"fs\0")
    count = 0
    for root_str, dirnames, filenames in os.walk(cwd):
        dirnames[:] = sorted(d for d in dirnames if d not in _FALLBACK_SKIP_DIRS and not (Path(root_str) / d).is_symlink())
        for name in sorted(filenames):
            if count >= _FALLBACK_MAX_FILES:
                break
            path = Path(root_str) / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(cwd).as_posix()
            hasher.update(rel.encode("utf-8", errors="replace") + b"\0")
            try:
                stat = path.stat()
                hasher.update(f"{stat.st_size}:".encode())
                if stat.st_size <= _FALLBACK_MAX_BYTES:
                    hasher.update(path.read_bytes())
                else:
                    hasher.update(f"{stat.st_mtime_ns}".encode())
            except OSError:
                hasher.update(b"ERR")
            hasher.update(b"\0")
            count += 1
        if count >= _FALLBACK_MAX_FILES:
            break
    return hasher.hexdigest()


async def run_verify(
    settings: Settings,
    project: str,
    contract: VerifyContract,
    *,
    cwd: Path | None = None,
    cached_ok_hash: str | None = None,
) -> VerifyResult:
    """Run a project's verification contract deterministically with zero LLM tokens."""
    work_dir = cwd if cwd is not None else project_path(settings.omni_projects_dir, project).resolve()
    state_hash = git_state_hash(work_dir)
    if cached_ok_hash and cached_ok_hash == state_hash:
        return VerifyResult(
            ok=True,
            exit_code=0,
            timed_out=False,
            duration=0.0,
            output="",
            error_excerpt="",
            state_hash=state_hash,
            error_hash="",
            skipped_cached=True,
        )
    raw = await scripts_runner.execute(settings, project, contract.command, timeout=contract.timeout)
    excerpt = raw.get("error_excerpt") or ""
    error_hash = hashlib.sha256(excerpt.encode("utf-8")).hexdigest() if excerpt else ""
    post_hash = git_state_hash(work_dir)
    return VerifyResult(
        ok=bool(raw["ok"]),
        exit_code=int(raw["exit_code"]),
        timed_out=bool(raw["timed_out"]),
        duration=float(raw["duration"]),
        output=str(raw.get("output") or ""),
        error_excerpt=excerpt,
        state_hash=post_hash,
        error_hash=error_hash,
        skipped_cached=False,
    )

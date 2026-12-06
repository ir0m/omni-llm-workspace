"""Deterministic zero-token script discovery and execution.

Discovers project scripts (`scripts/`, `tools/`, `Makefile`, `package.json`) and runs them (or saved
reusable commands) without burning LLM tokens, recording concise outcomes in the server-wide shared log.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import time
from pathlib import Path
from typing import Any

from .config import Settings
from .files import ProjectFiles
from .projects import ProjectError, is_project, project_path

OUTPUT_LIMIT = 64 * 1024
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
SAVED_SCRIPTS_KEY = "saved_scripts"
MAKE_TARGET = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?!=)")
ERROR_LINE = re.compile(r"(error|fail|failed|exception|traceback|assertionerror|ng:|panic:|fatal:)", re.I)


class ScriptError(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status, self.message = status, message
        super().__init__(message)


def _denied(command: str, patterns: list[str]) -> str | None:
    lowered = command.casefold()
    for pattern in patterns:
        p = pattern.strip()
        if p and p.casefold() in lowered:
            return p
    return None


def discover(settings: Settings, project: str) -> list[dict[str, Any]]:
    """Lists runnable scripts found in a project (read-only)."""
    files = ProjectFiles(settings, project)
    root = files.root
    found: list[dict[str, Any]] = []

    for folder in ("scripts", "tools"):
        target = root / folder
        if not target.is_dir() or target.is_symlink():
            continue
        try:
            entries = sorted(target.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink() or not entry.is_file() or entry.name.startswith("."):
                continue
            rel = f"{folder}/{entry.name}"
            if not files.allowed((folder, entry.name)):
                continue
            ext = entry.suffix.lower()
            is_exec = os.access(entry, os.X_OK)
            if is_exec:
                cmd = f"./{rel}"
            elif ext == ".sh":
                cmd = f"bash {rel}"
            elif ext == ".py":
                cmd = f"python3 {rel}"
            elif ext in (".js", ".mjs", ".cjs"):
                cmd = f"node {rel}"
            else:
                continue
            found.append({"id": f"file:{rel}", "name": rel, "command": cmd, "source": folder})

    makefile = root / "Makefile"
    if makefile.is_file() and not makefile.is_symlink():
        try:
            for line in makefile.read_text(encoding="utf-8", errors="replace").splitlines()[:400]:
                match = MAKE_TARGET.match(line)
                if match:
                    target_name = match.group(1)
                    if not target_name.startswith("."):
                        found.append({"id": f"make:{target_name}", "name": f"make {target_name}",
                                      "command": f"make {target_name}", "source": "Makefile"})
        except OSError:
            pass

    pkg = root / "package.json"
    if pkg.is_file() and not pkg.is_symlink():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="replace"))
            scripts = data.get("scripts")
            if isinstance(scripts, dict):
                for key in list(scripts.keys())[:40]:
                    if isinstance(key, str) and key:
                        found.append({"id": f"npm:{key}", "name": f"npm run {key}",
                                      "command": f"npm run {key}", "source": "package.json"})
        except (OSError, ValueError):
            pass

    return found[:120]


def compact_error_excerpt(output: str, max_lines: int = 50) -> str:
    lines = output.splitlines()
    if len(lines) <= max_lines:
        return output.strip()
    picked: set[int] = set()
    for idx, line in enumerate(lines):
        if ERROR_LINE.search(line):
            for near in range(max(0, idx - 2), min(len(lines), idx + 4)):
                picked.add(near)
    for idx in range(max(0, len(lines) - 20), len(lines)):
        picked.add(idx)
    ordered = sorted(picked)[-max_lines:]
    out: list[str] = []
    prev = -2
    for idx in ordered:
        if idx > prev + 1 and out:
            out.append("…")
        out.append(lines[idx])
        prev = idx
    return "\n".join(out).strip()


async def execute(settings: Settings, project: str, command: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    if not settings.omni_allow_terminal:
        raise ScriptError(403, "スクリプト実行は無効です。OMNI_ALLOW_TERMINAL=true の設定が必要です")
    cmd = command.strip()
    if not cmd or "\0" in cmd:
        raise ScriptError(400, "コマンドを入力してください")
    blocked = _denied(cmd, settings.shell_deny())
    if blocked:
        raise ScriptError(403, f"拒否リストに含まれるコマンドは実行できません: {blocked}")
    try:
        cwd = project_path(settings.omni_projects_dir, project).resolve(strict=True)
        if not cwd.is_dir() or not is_project(settings.omni_projects_dir, project):
            raise ScriptError(404, "プロジェクトが見つかりません")
    except (ProjectError, OSError) as exc:
        raise ScriptError(404, "プロジェクトが見つかりません") from exc

    env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL") if key in os.environ}
    bound = max(5, min(int(timeout), MAX_TIMEOUT))
    started = time.monotonic()
    timed_out = False
    process = await asyncio.create_subprocess_exec(
        "/bin/bash", "-lc", cmd,
        cwd=str(cwd), env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        raw, _ = await asyncio.wait_for(process.communicate(), bound)
    except TimeoutError:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        raw, _ = await process.communicate()
    duration = round(time.monotonic() - started, 2)
    truncated = len(raw) > OUTPUT_LIMIT
    if truncated:
        raw = raw[: OUTPUT_LIMIT // 2] + b"\n... (output truncated) ...\n" + raw[-(OUTPUT_LIMIT // 2):]
    text = raw.decode("utf-8", errors="replace")
    exit_code = -1 if timed_out else (process.returncode if process.returncode is not None else -1)
    return {
        "ok": exit_code == 0 and not timed_out,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration": duration,
        "output": text,
        "error_excerpt": "" if exit_code == 0 and not timed_out else compact_error_excerpt(text),
        "truncated": truncated,
    }

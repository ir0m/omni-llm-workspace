"""Server-wide shared activity and knowledge ledger (`shared-log.jsonl`).

All sessions, agents and script runs share one append-only log under OMNI_DATA_DIR so agents can query
recent decisions, lessons, runs and script outcomes in a few hundred tokens instead of repeating work.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 4 * 1024 * 1024
KEEP_ENTRIES = 2000
KINDS = frozenset({"run", "script", "git", "note", "decision", "lesson"})
MANUAL_KINDS = frozenset({"note", "decision", "lesson"})

_lock = threading.Lock()


def log_path(data_dir: Path) -> Path:
    return data_dir / "shared-log.jsonl"


def _read_all(path: Path) -> list[dict[str, Any]]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    items: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue  # tolerate partial/corrupt lines
        if isinstance(obj, dict) and obj.get("id"):
            items.append(obj)
    return items


def _rewrite(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    content = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def append(
    data_dir: Path,
    *,
    kind: str,
    title: str,
    summary: str = "",
    project: str | None = None,
    source: str = "app",
    tags: list[str] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unsupported kind: {kind}")
    entry: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "at": int(time.time() * 1000),
        "kind": kind,
        "project": project or None,
        "source": str(source)[:80],
        "title": str(title).strip()[:240],
        "summary": str(summary).strip()[:1200],
        "tags": [str(tag).strip()[:40] for tag in (tags or []) if str(tag).strip()][:12],
        "meta": meta or {},
    }
    path = log_path(data_dir)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                items = _read_all(path)[-KEEP_ENTRIES:]
                _rewrite(path, items)
        except OSError:
            pass
    return entry


def query(
    data_dir: Path,
    *,
    project: str | None = None,
    kind: str | None = None,
    q: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    path = log_path(data_dir)
    with _lock:
        items = _read_all(path)
    needle = q.strip().casefold()
    matched: list[dict[str, Any]] = []
    for item in reversed(items):
        if project and item.get("project") != project:
            continue
        if kind and item.get("kind") != kind:
            continue
        if needle:
            haystack = " ".join([
                str(item.get("title") or ""),
                str(item.get("summary") or ""),
                str(item.get("project") or ""),
                " ".join(str(t) for t in item.get("tags") or []),
            ]).casefold()
            if needle not in haystack:
                continue
        matched.append(item)
        if len(matched) >= limit:
            break
    return matched


def delete(data_dir: Path, entry_id: str) -> bool:
    path = log_path(data_dir)
    with _lock:
        items = _read_all(path)
        kept = [item for item in items if item.get("id") != entry_id]
        if len(kept) == len(items):
            return False
        _rewrite(path, kept)
        return True


def compact_markdown(entries: list[dict[str, Any]], max_chars: int = 2400) -> str:
    """Compact reverse-chronological digest designed for low-token AI context injection."""
    if not entries:
        return "（共有ログはまだありません）"
    lines: list[str] = []
    used = 0
    for item in entries:
        ts = time.strftime("%m/%d %H:%M", time.localtime((item.get("at") or 0) / 1000))
        proj = f"[{item['project']}] " if item.get("project") else ""
        tags = f" ({', '.join(item['tags'])})" if item.get("tags") else ""
        head = f"- {ts} `{item.get('kind', 'note')}` {proj}**{item.get('title', '')}**{tags}"
        body = (item.get("summary") or "").replace("\n", " ").strip()
        line = f"{head}: {body}" if body else head
        if len(line) > 360:
            line = line[:357] + "…"
        if used + len(line) + 1 > max_chars and lines:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)

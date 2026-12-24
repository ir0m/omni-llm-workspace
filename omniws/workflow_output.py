"""What the models of a workflow did, turn by turn: one JSONL file per workflow under OMNI_DATA_DIR.

A checkpoint holds only what the next step needs. The whole record (text, thoughts, edits, commands with their
output, who allowed what) is written here when a turn ends, so the screen can show it later.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
FIELD_LIMIT = 30_000  # characters of one text, diff or command output
FILE_LIMIT = 24 * 1024 * 1024
_ID = re.compile(r"[0-9a-fA-F-]{1,64}")
_lock = threading.Lock()


def _path(data_dir: Path, workflow_id: str) -> Path:
    if not _ID.fullmatch(workflow_id):
        raise ValueError("invalid workflow id")
    return data_dir / "workflow-output" / f"{workflow_id}.jsonl"


def _short(text: Any) -> Any:
    if not isinstance(text, str) or len(text) <= FIELD_LIMIT:
        return text
    half = FIELD_LIMIT // 2
    return f"{text[:half]}\n…（{len(text) - FIELD_LIMIT:,}文字を省略）…\n{text[-half:]}"


def trimmed(entry: dict[str, Any]) -> dict[str, Any]:
    entry = copy.deepcopy(entry)
    entry["prompt"] = _short(entry.get("prompt"))
    for block in entry.get("blocks") or []:
        for key in ("text", "diff", "output"):
            if key in block:
                block[key] = _short(block[key])
    return entry


def append(data_dir: Path, workflow_id: str, entry: dict[str, Any]) -> None:
    """Never fails a workflow: a record that can't be written is only logged."""
    try:
        path = _path(data_dir, workflow_id)
        line = json.dumps(trimmed(entry), ensure_ascii=False) + "\n"
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.exists() and path.stat().st_size > FILE_LIMIT:
                return
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line)
    except (OSError, ValueError, TypeError):
        log.exception("recording the output of workflow %s failed", workflow_id)


def delete(data_dir: Path, workflow_id: str) -> None:
    try:
        with _lock:
            _path(data_dir, workflow_id).unlink(missing_ok=True)
    except (OSError, ValueError):
        log.exception("deleting the output of workflow %s failed", workflow_id)


def read(data_dir: Path, workflow_id: str) -> list[dict[str, Any]]:
    try:
        raw = _path(data_dir, workflow_id).read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return []
    entries = []
    for line in raw.split("\n"):
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the end of a line cut off by a crash
        if isinstance(entry, dict):
            entries.append(entry)
    return entries

"""What a model without file tools is shown of a project: the list of files and those the request is about.

Only files Git knows or doesn't ignore, never secrets, nothing outside the folder.
"""

from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath

from .agents.policy import sensitive_path
from .config import Settings

LIST_LIMIT = 400  # paths
TEXT_LIMIT = 24_000  # characters of all contents together
FILE_LIMIT = 8_000
NOTES = ("AGENTS.md", "CLAUDE.md", "README.md")


def files(cwd: Path, settings: Settings, *options: str) -> list[str]:
    options = options or ("--cached", "--others")
    try:
        found = subprocess.run(["git", "-C", str(cwd), "ls-files", "-z", "--exclude-standard", *options],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    paths = {raw.decode("utf-8", "replace") for raw in found.stdout.split(b"\0") if raw}
    return sorted(path for path in paths if not sensitive_path(path, cwd, settings))


def text(cwd: Path, path: str, settings: Settings, limit: int = FILE_LIMIT) -> str | None:
    """The start of a text file; None for anything else, and for links that lead outside or to a secret."""
    try:
        root, target = cwd.resolve(), (cwd / path).resolve()
        if not target.is_relative_to(root) or not target.is_file() or sensitive_path(str(target.relative_to(root)), root, settings):
            return None
        with target.open("rb") as stream:
            raw = stream.read(limit * 4)
    except OSError:
        return None
    if b"\0" in raw:
        return None
    content = raw.decode("utf-8", "replace")
    return content if len(content) <= limit else content[:limit] + "\n…（以下省略）"


def verify_steps(cwd: Path, changed: list[str], settings: Settings, most: int = 3) -> list[tuple[str, str]]:
    """How to try the project out: for each changed file the nearest .claude/skills/verify/SKILL.md above it.
    Agents can't read .claude themselves, so this hands over exactly these files, and only as Git knows them (no links)."""
    root = cwd.resolve()
    found: dict[str, str] = {}
    for name in changed or ["."]:
        for folder in PurePosixPath(name).parents if name != "." else (PurePosixPath("."),):
            path = (folder / ".claude/skills/verify/SKILL.md").as_posix()
            if path in found:
                break
            target = root / path
            if ".." in folder.parts or not target.is_file() or target.resolve() != target:
                continue
            known = subprocess.run(["git", "--literal-pathspecs", "-C", str(root), "ls-files", "-z", "--cached", "--", path],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False, timeout=15)
            if known.stdout != path.encode() + b"\0":
                continue
            with target.open("rb") as stream:
                content = stream.read(FILE_LIMIT * 4).decode("utf-8", "replace")
            found[path] = content if len(content) <= FILE_LIMIT else content[:FILE_LIMIT] + "\n…（以下省略）"
            break
        if len(found) >= most:
            break
    return list(found.items())


def describe(cwd: Path, settings: Settings, request: str) -> str:
    """The files the request names come first, then the project's notes, as far as there is room."""
    paths = files(cwd, settings)
    if not paths:
        return ""
    named = [path for path in paths if path in request or (len(name := path.rsplit("/", 1)[-1]) > 4 and "." in name and name in request)]
    parts = ["# プロジェクトのファイル一覧", *paths[:LIST_LIMIT]]
    if len(paths) > LIST_LIMIT:
        parts.append(f"…（ほか {len(paths) - LIST_LIMIT} 件）")
    room = TEXT_LIMIT
    for path in dict.fromkeys([*named, *(note for note in NOTES if note in paths)]):
        content = text(cwd, path, settings, min(FILE_LIMIT, room))
        if content is None:
            continue
        parts += ["", f"# {path} の内容", content]
        room -= len(content)
        if room < 500:
            break
    return "\n".join(parts)

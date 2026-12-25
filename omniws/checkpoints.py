"""The state of a working copy before each turn of a graph, kept as hidden Git refs so it can be brought back.

A checkpoint is a commit of everything Git doesn't ignore, on top of the commit the copy was at. It lives under
refs/omni/checkpoints/<workflow>/<id>, outside every branch, and is never pushed by itself. Making one touches
neither the files nor the index. Untracked secrets are not saved, and a restore never touches them.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path

from .agents.policy import sensitive_path
from .config import Settings

PREFIX = "refs/omni/checkpoints"
SIZE_LIMIT = 200 * 1024 * 1024  # of all untracked files together
_ID = re.compile(r"[0-9a-fA-F-]{1,64}")


class CheckpointError(Exception):
    """With a message for the user."""


def _git(root: Path, *args: str, index: Path | None = None, data: bytes | None = None, options: list[str] | None = None) -> bytes:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "omni", "GIT_AUTHOR_EMAIL": "omni@localhost",
           "GIT_COMMITTER_NAME": "omni", "GIT_COMMITTER_EMAIL": "omni@localhost"}
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    command = ["git", "--no-pager", "--literal-pathspecs", "-C", str(root), "-c", "core.fsmonitor=false",
               "-c", f"core.hooksPath={os.devnull}", *(options or []), *args]
    try:
        done = subprocess.run(command, input=data or b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckpointError("Git の処理が時間内に完了しませんでした") from exc
    if done.returncode:
        raise CheckpointError(f"Git の処理に失敗しました: {done.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return done.stdout


def _text(value: bytes) -> str:
    return os.fsdecode(value).strip()


def ref_of(workflow_id: str, checkpoint: str) -> str:
    if not _ID.fullmatch(workflow_id) or not _ID.fullmatch(checkpoint):
        raise CheckpointError("保存した状態が見つかりません")
    return f"{PREFIX}/{workflow_id}/{checkpoint}"


def _no_filters(root: Path) -> list[str]:
    """Filters (as of Git LFS) are programs of the repository's config: files are saved as they are instead."""
    options: list[str] = []
    names = {entry.split(b"\n", 1)[0].decode("utf-8", "replace") for entry in _git(root, "config", "--null", "--list", "--includes").split(b"\0")}
    for driver in sorted({name.rsplit(".", 1)[0] for name in names if name.startswith("filter.")}):
        for key, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
            options += ["-c", f"{driver}.{key}={value}"]
    return options


def _quiet(root: Path) -> Callable[..., bytes]:
    """Every command that looks at an index may read files, and that alone would start a filter."""
    return partial(_git, root, options=_no_filters(root))


def _snapshot(root: Path, index: Path, note: str, settings: Settings, git: Callable[..., bytes]) -> str:
    """A commit of the folder as it is now; `index` ends up describing exactly that."""
    current = root / _text(git("rev-parse", "--git-path", "index"))
    if current.is_file():
        shutil.copyfile(current, index)
    else:
        git("read-tree", "HEAD", index=index)
    git("add", "-u", index=index)
    paths, size = [], 0
    for raw in git("ls-files", "--others", "--exclude-standard", "-z", index=index).split(b"\0"):
        path = os.fsdecode(raw)
        if not path or path.endswith("/") or sensitive_path(path, root, settings):  # "/": a repository of its own
            continue
        try:
            size += (root / path).lstat().st_size
        except OSError:
            continue
        paths.append(raw)
    if size > SIZE_LIMIT:
        raise CheckpointError(f"追跡していないファイルが合計 {SIZE_LIMIT // 1024 // 1024} MB を超えています")
    if paths:
        git("update-index", "--add", "--remove", "-z", "--stdin", index=index, data=b"\0".join(paths) + b"\0")
    tree = _text(git("write-tree", index=index))
    return _text(git("commit-tree", tree, "-p", "HEAD", data=note.encode()))


def save(root: Path, workflow_id: str, checkpoint: str, project: str, settings: Settings) -> None:
    with tempfile.TemporaryDirectory(prefix="omni-checkpoint-") as folder:
        commit = _snapshot(root, Path(folder) / "index", project, settings, _quiet(root))
    _git(root, "update-ref", ref_of(workflow_id, checkpoint), commit)


def _in_the_way(root: Path, now: str, wanted: str) -> str | None:
    """A file `now` doesn't hold where `wanted` puts one. Git itself would overwrite an ignored file without a word."""
    saved = set(_git(root, "ls-tree", "-r", "-z", "--name-only", now).split(b"\0"))
    top = os.fsencode(root)
    fields = _git(root, "diff-tree", "-r", "-z", "--no-renames", "--diff-filter=A", "--name-only", now, wanted).split(b"\0")
    for path in filter(None, fields):
        parts = path.split(b"/")
        for count in range(1, len(parts) + 1):
            here = b"/".join(parts[:count])
            full = os.path.join(top, here)
            if not os.path.lexists(full):
                break
            if os.path.islink(full) or not os.path.isdir(full):
                if here not in saved:
                    return os.fsdecode(here)
                break
        else:  # a folder where the file goes
            for folder, folders, files in os.walk(os.path.join(top, path)):
                for name in [*files, *(item for item in folders if os.path.islink(os.path.join(folder, item)))]:
                    inner = os.path.relpath(os.path.join(folder, name), top)
                    if inner not in saved:
                        return os.fsdecode(inner)
    return None


def restore(root: Path, branch: str, workflow_id: str, checkpoint: str, undo: str, project: str, settings: Settings) -> None:
    """Files and branch as they were at the checkpoint; what is there now is saved as `undo` first."""
    try:
        wanted = _text(_git(root, "rev-parse", "--verify", "--quiet", ref_of(workflow_id, checkpoint) + "^{commit}"))
    except CheckpointError as exc:
        raise CheckpointError("保存した状態が見つかりません") from exc
    if _text(_git(root, "log", "-1", "--format=%B", wanted)) != project:
        raise CheckpointError("この作業コピーの状態ではありません")
    for name in ("index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if (root / _text(_git(root, "rev-parse", "--git-path", name))).exists():
            raise CheckpointError("作業コピーで Git の操作が途中です。終えるか取り消してから戻してください")
    git = _quiet(root)
    head = _text(git("rev-parse", "HEAD"))
    base = _text(git("rev-parse", wanted + "^"))
    with tempfile.TemporaryDirectory(prefix="omni-checkpoint-") as folder:
        index = Path(folder) / "index"
        now = _snapshot(root, index, project, settings, git)
        git("update-ref", ref_of(workflow_id, undo), now)
        if path := _in_the_way(root, now, wanted):
            raise CheckpointError(f"保存していないファイル（Git で無視しているもの・秘密のファイル）と重なるため、戻せません: {path}")
        git("read-tree", "-m", "-u", now, wanted, index=index)
        try:
            git("update-ref", f"refs/heads/{branch}", base, head)
        except CheckpointError:
            git("read-tree", "-m", "-u", wanted, now, index=index)
            raise
    git("read-tree", "--reset", base)
    try:
        git("update-index", "-q", "--refresh")
    except CheckpointError:
        pass  # says that files differ from the commit, as they should


def forget(root: Path, workflow_id: str) -> None:
    refs = _text(_git(root, "for-each-ref", "--format=%(refname)", f"{PREFIX}/{workflow_id}/")).splitlines()
    if refs:
        _git(root, "update-ref", "--stdin", data="".join(f"delete {ref}\n" for ref in refs).encode())

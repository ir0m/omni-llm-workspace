"""Materialize a published local catalog without running any generator code."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

from . import projects

ERROR = "テンプレートを読み込めません。カタログを更新してください"


def catalog(root: Path) -> list[dict]:
    candidates = (
        root / "core" / "dev-blueprints" / "irom-catalog.json",
        root / "core" / "irom-dev-template" / "irom-catalog.json",
        root / "irom-dev-template" / "irom-catalog.json",
    )
    path = next((p for p in candidates if p.is_file()), None)
    if path is None:
        return []
    try:
        if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 4_000_000:
            raise ValueError
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["format"] != 1:
            raise ValueError
        orgs = doc["organizations"]
        for org in orgs:
            for row in [org, *org["themes"], *org["templates"]]:
                if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", row["id"]) or not isinstance(row["name"], str):
                    raise ValueError
            for theme in org["themes"]:
                if not isinstance(theme["css"], str) or not isinstance(theme.get("snapshot"), dict):
                    raise ValueError
            for t in org["templates"]:
                if t["base"] not in ("web", "cli", "minimal") or not isinstance(t["files"], dict):
                    raise ValueError
                if not all(isinstance(t[k], str) for k in ("version", "description", "theme")):
                    raise ValueError
                for rel, text in t["files"].items():
                    if not isinstance(text, str) or (rel != ".gitignore" and not all(
                        re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) for part in rel.split("/")
                    )):
                        raise ValueError
        return orgs
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise projects.ProjectError("invalid_catalog", ERROR) from exc


def summary(root: Path) -> list[dict]:
    return [{"id": org["id"], "name": org["name"],
             "themes": [{"id": t["id"], "name": t["name"]} for t in org["themes"]],
             "templates": [{k: t[k] for k in ("id", "name", "theme", "base", "description", "version")}
                           for t in org["templates"]]} for org in catalog(root)]


def _read_indexed_assets(base: Path, kind: str, key: str) -> list[dict]:
    folder = base / kind
    index_path = folder / "index.json"
    if not folder.is_dir() or folder.is_symlink() or not index_path.is_file() or index_path.is_symlink():
        return []
    try:
        if index_path.stat().st_size > 200_000:
            return []
        doc = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return []
        entries = doc.get(key)
        if not isinstance(entries, list):
            return []
        out: list[dict] = []
        for item in entries[:50]:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "")
            rel_file = str(item.get("file") or "")
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", item_id) or not re.fullmatch(r"[A-Za-z0-9_.-]+", rel_file):
                continue
            target = folder / rel_file
            if (not target.is_file() or target.is_symlink() or not target.resolve().is_relative_to(folder.resolve())
                    or target.stat().st_size > 200_000):
                continue
            out.append({
                "id": item_id,
                "name": str(item.get("name") or item_id)[:80],
                "description": str(item.get("description") or "")[:240],
                "category": str(item.get("category") or "")[:40],
                "defaultFilename": str(item.get("defaultFilename") or rel_file)[:80],
                "content": target.read_text(encoding="utf-8"),
            })
        return out
    except (OSError, ValueError, TypeError):
        return []


def blueprints_assets(root: Path) -> dict[str, list[dict]]:
    resolved_root = root.resolve()
    candidates = (root / "core" / "dev-blueprints", root / "dev-blueprints")
    base = next(
        (p for p in candidates if p.is_dir() and not p.is_symlink() and p.resolve().is_relative_to(resolved_root)),
        None,
    )
    if base is None:
        return {"prompts": [], "typst": []}
    return {
        "prompts": _read_indexed_assets(base, "prompts", "prompts"),
        "typst": _read_indexed_assets(base, "typst", "templates"),
    }


def pick(items, key):
    for item in items:
        if item["id"] == key:
            return item
    raise projects.ProjectError("invalid_template", ERROR)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def create(root: Path, name: str, git_init: bool, choice: dict) -> Path:
    org = pick(catalog(root), choice["org"])
    t = pick(org["templates"], choice["template"])
    theme = pick(org["themes"], choice["theme"])
    if choice["version"] != t["version"]:
        raise projects.ProjectError("invalid_version", ERROR)
    files = dict(t["files"])
    meta = {**choice, "base": t["base"], "hashes": {rel: digest(text) for rel, text in files.items()}}
    if t["base"] == "web":
        files["web/src/irom-theme.css"] = theme["css"]
        meta.update(adapter="web", style_hash=digest(theme["css"]), snapshot=theme["snapshot"])
    files[".irom.json"] = json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    path = projects.prepare_parent(root, name)
    try:
        path.mkdir()
    except FileExistsError as exc:
        raise projects.ProjectError("exists", "同じ名前のフォルダがあります") from exc
    try:
        for rel, text in files.items():
            target = path / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as f:
                f.write(text)
            if rel == "scripts/check":
                target.chmod(0o755)
        if git_init:
            projects.run_git(["init", "-b", "main"], cwd=path)
        projects.register(root, name)
    except (OSError, projects.ProjectError) as exc:
        shutil.rmtree(path)
        raise projects.ProjectError("template_failed", "テンプレートの展開に失敗しました") from exc
    return path

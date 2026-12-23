"""Architectural invariants enforced mechanically on every `scripts/check` run."""

from __future__ import annotations

import ast
from pathlib import Path

from fastapi.routing import APIRoute

from omniws.auth import require_user
from omniws.main import create_app

from .conftest import make_settings

REPO_ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = REPO_ROOT / "omniws" / "engine"
TESTS_DIR = REPO_ROOT / "tests"

FORBIDDEN_ENGINE_IMPORTS = frozenset({"fastapi", "starlette"})
FORBIDDEN_FRAMEWORKS = (
    "langgraph",
    "langchain",
    "crewai",
    "autogen",
    "pyautogen",
    "llama-index",
    "llamaindex",
    "pydantic-ai",
)
PUBLIC_API_PATHS = frozenset({"/api/health"})
PUBLIC_API_PREFIXES = ("/api/auth/",)


def _iter_python_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.rglob("*.py") if "__pycache__" not in p.parts)


def test_engine_does_not_import_web_layer():
    """Keep `omniws/engine/` pure Python without FastAPI/Starlette or `omniws.api` coupling."""
    violations: list[str] = []
    for path in _iter_python_files(ENGINE_DIR):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(REPO_ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in FORBIDDEN_ENGINE_IMPORTS or alias.name == "omniws.api" or alias.name.startswith("omniws.api."):
                        violations.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                top = module.split(".")[0]
                if top in FORBIDDEN_ENGINE_IMPORTS:
                    violations.append(f"{rel}:{node.lineno}: from {module} import ...")
                if module == "omniws.api" or module.startswith("omniws.api."):
                    violations.append(f"{rel}:{node.lineno}: from {module} import ...")
                if node.level >= 1 and (module == "api" or module.startswith("api.")):
                    violations.append(f"{rel}:{node.lineno}: relative import from {module}")
                if node.level >= 1 and not module:
                    for alias in node.names:
                        if alias.name == "api":
                            violations.append(f"{rel}:{node.lineno}: relative import api")
    assert not violations, "omniws/engine/ must not depend on the web/API layer:\n" + "\n".join(violations)


def test_no_external_orchestration_frameworks():
    """Ensure orchestration stays zero-dependency with respect to external agent frameworks."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    found = [fw for fw in FORBIDDEN_FRAMEWORKS if f'"{fw}' in pyproject or f"'{fw}" in pyproject]
    assert not found, f"Unexpected external orchestration framework(s) in pyproject.toml: {found}"


def test_all_http_api_routes_require_auth(tmp_path):
    """Every `/api/*` HTTP route outside the explicit public allowlist must depend on `require_user`."""
    settings = make_settings(tmp_path)
    app = create_app(settings, web_dist=Path("/nonexistent"), agents={})
    unprotected: list[str] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if not route.path.startswith("/api/"):
            continue
        if route.path in PUBLIC_API_PATHS or route.path.startswith(PUBLIC_API_PREFIXES):
            continue
        deps = [dep.call for dep in route.dependant.dependencies]
        if require_user not in deps:
            unprotected.append(f"{','.join(sorted(route.methods or []))} {route.path}")
    assert not unprotected, "API routes missing `require_user`:\n" + "\n".join(unprotected)


def test_tests_do_not_reference_production_data_dir():
    """Guard against tests reading or writing the running server's `./data` directory."""
    this_file = Path(__file__).resolve()
    violations: list[str] = []
    for path in _iter_python_files(TESTS_DIR):
        if path.resolve() == this_file:
            continue
        source = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if 'ROOT / "data"' in line or "ROOT / 'data'" in line:
                violations.append(f"{path.relative_to(REPO_ROOT)}:{lineno}: {stripped}")
    assert not violations, "Tests must never reference production ROOT / 'data':\n" + "\n".join(violations)

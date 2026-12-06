"""Antigravity CLI (`agy acp`) through the same ACP client as OpenCode.

Uses only the CLI's own Google login; the app never sees those credentials. Off unless OMNI_ALLOW_AGY is set:
whether Antigravity's terms allow driving the CLI from another app is unclear, so it is personal use at the
user's own risk (as with the Claude subscription).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import shutil
import time
from collections.abc import AsyncIterator, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Settings
from ..events import Update
from ..providers.base import ModelInfo, ProviderError
from .acp import AcpConnection, AcpError
from .base import Turn
from .opencode import OpenCodeAgent

DEFAULT_MODEL = "default"
AUTH_REQUIRED = -32000  # ACP's "authentication required"
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
EFFORT_NAMES: dict[str, set[str]] = {
    "low": {"low"},
    "medium": {"medium"},
    "high": {"high"},
    "xhigh": {"xhigh", "extra", "extra high"},
    "max": {"max"},
}
SUFFIX_LABEL = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")
MODELS_SECONDS = 600
MODELS_TIMEOUT = 30
USAGE_SECONDS = 30
USAGE_CACHE_SECONDS = 60
WINDOW_ORDER = {"5h": 0, "weekly": 1}
WINDOW_LABEL = {"5h": "5時間", "weekly": "週"}


def find_executable() -> str | None:
    found = shutil.which("agy")
    local = Path.home() / ".local" / "bin" / "agy"
    return found or (str(local) if local.is_file() else None)


def order_efforts(efforts: Iterable[str]) -> tuple[str, ...]:
    """Deduplicates effort ids and orders known ones from low to max."""
    seen = list(dict.fromkeys(str(item) for item in efforts if item))
    rank = {name: index for index, name in enumerate(EFFORT_ORDER)}
    return tuple(sorted(seen, key=lambda name: (rank.get(name, len(EFFORT_ORDER)), seen.index(name))))


def split_variant(variant_id: str, variant_name: str) -> tuple[str, str, str | None]:
    """Splits `gemini-4-neon-high` / `Gemini 4 Neon (High)` into base model id, display name and effort."""
    for effort in EFFORT_ORDER:
        suffix = f"-{effort}"
        if not variant_id.endswith(suffix) or len(variant_id) <= len(suffix):
            continue
        base_id = variant_id[:-len(suffix)]
        match = SUFFIX_LABEL.match(variant_name)
        if match and match.group(2).strip().lower() in EFFORT_NAMES[effort]:
            return base_id, match.group(1).strip() or base_id, effort
        if variant_name == variant_id:
            return base_id, base_id, effort
    return variant_id, variant_name, None


def parse_models(text: str) -> list[dict[str, Any]]:
    """Parses `agy models` stdout (`<id>\\t<name>` per line) into base models with their efforts."""
    grouped: dict[str, dict[str, Any]] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if "\t" not in line:
            continue
        variant_id, variant_name = (part.strip() for part in line.split("\t", 1))
        if not variant_id or variant_id == DEFAULT_MODEL:
            continue
        base_id, base_name, effort = split_variant(variant_id, variant_name or variant_id)
        entry = grouped.setdefault(base_id, {"id": base_id, "name": base_name, "efforts": []})
        if effort and effort not in entry["efforts"]:
            entry["efforts"].append(effort)
    return [{"id": item["id"], "name": item["name"], "efforts": list(order_efforts(item["efforts"]))}
            for item in grouped.values()]


def _collect_select_options(option: dict[str, Any] | None) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []

    def collect(items: list[Any]) -> None:
        for item in items or []:
            if not isinstance(item, dict):
                continue
            if isinstance(item.get("options"), list):
                collect(item["options"])
            elif item.get("value"):
                found.append({"id": str(item["value"]), "name": str(item.get("name") or item["value"])})

    collect((option or {}).get("options") or [])
    return found


def model_options(result: dict[str, Any]) -> list[dict[str, Any]]:
    """The model choices in session/new's configOptions (flat or grouped), enriched with per-model efforts."""
    config_options = result.get("configOptions") or []
    model_opt = next((item for item in config_options if isinstance(item, dict) and item.get("id") == "model"), None)
    thought_opt = next((item for item in config_options if isinstance(item, dict) and item.get("id") == "thought_level"), None)
    models = _collect_select_options(model_opt)
    by_id: dict[str, dict[str, Any]] = {}
    for item in models:
        by_id[item["id"]] = {"id": item["id"], "name": item["name"], "efforts": []}

    available = (result.get("models") or {}).get("availableModels") or []
    for variant in available:
        if not isinstance(variant, dict):
            continue
        variant_id = str(variant.get("modelId") or "")
        variant_name = str(variant.get("name") or variant_id)
        if not variant_id:
            continue
        matched = False
        for base_id in sorted(by_id, key=len, reverse=True):
            if variant_id.startswith(f"{base_id}-"):
                effort = variant_id[len(base_id) + 1:]
                if effort and effort not in by_id[base_id]["efforts"]:
                    by_id[base_id]["efforts"].append(effort)
                matched = True
                break
            if variant_id == base_id:
                matched = True
                break
        if not matched and not models:
            base_id, base_name, effort = split_variant(variant_id, variant_name)
            entry = by_id.setdefault(base_id, {"id": base_id, "name": base_name, "efforts": []})
            if effort and effort not in entry["efforts"]:
                entry["efforts"].append(effort)

    current_model = model_opt.get("currentValue") if isinstance(model_opt, dict) else None
    if current_model and current_model in by_id and thought_opt:
        for opt in _collect_select_options(thought_opt):
            if opt["id"] not in by_id[current_model]["efforts"]:
                by_id[current_model]["efforts"].append(opt["id"])

    out: list[dict[str, Any]] = []
    for item in by_id.values():
        efforts = list(order_efforts(item["efforts"]))
        entry: dict[str, Any] = {"id": item["id"], "name": item["name"]}
        if efforts:
            entry["efforts"] = efforts
        out.append(entry)
    return out


def _group_label(name: str) -> str:
    lowered = name.lower()
    if "gemini" in lowered:
        return "Gemini"
    if "claude" in lowered and "gpt" in lowered:
        return "Claude/GPT"
    if "claude" in lowered:
        return "Claude"
    return name


def _parse_iso_time(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None
    return ts if ts > 0 else None


def parse_usage(payload: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """Extracts usage windows from `agy -p /usage --output-format json`."""
    data = ((payload.get("command") or {}).get("data")) if isinstance(payload, dict) else None
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return []
    windows: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        prefix = _group_label(str(group.get("name") or "").strip())
        buckets = [item for item in (group.get("buckets") or []) if isinstance(item, dict)]
        buckets.sort(key=lambda b: WINDOW_ORDER.get(str(b.get("window") or ""), 99))
        for bucket in buckets:
            remaining = bucket.get("remaining_fraction")
            if not isinstance(remaining, (int, float)):
                continue
            used = max(0, min(100, round((1.0 - float(remaining)) * 100)))
            win_key = str(bucket.get("window") or "")
            win_label = WINDOW_LABEL.get(win_key, str(bucket.get("name") or win_key))
            label = f"{prefix} {win_label}".strip() if prefix else win_label
            windows.append({
                "label": label,
                "usedPercent": used,
                "resetsAt": _parse_iso_time(bucket.get("reset_time")),
                "status": None,
                "at": int(now),
            })
    return windows


class AgyAgent(OpenCodeAgent):
    id = "agy"
    label = "Antigravity（agy）"

    def __init__(self, settings: Settings, executable: str | None = None) -> None:
        super().__init__(settings, registry=None, executable=executable or find_executable())  # type: ignore[arg-type]
        self.models_file = settings.omni_data_dir / "agy-models.json"
        self.usage_file = settings.omni_data_dir / "agy-usage.json"
        self.models_at = 0.0
        self.usage_at = 0.0
        self.signed_in: bool | None = None
        self.tier: str | None = None
        self.open_efforts: dict[str, str | None] = {}
        self.default_efforts: dict[str, str | None] = {}
        self.refreshing: asyncio.Task | None = None
        self.refresh_pending = False

    def installed(self) -> bool:
        return self.executable is not None and self.settings.omni_allow_agy

    def acp_argv(self) -> list[str]:
        return [self.executable or "agy", "acp"]

    async def build_config(self) -> tuple[dict[str, str], str]:
        # Only HOME, PATH and LANG: no API keys from .env, agy uses its own login
        return self.base_env(), "agy"

    async def connect(self) -> AcpConnection:
        previous = self.connection
        connection = await super().connect()
        if connection is not previous:
            self.open_efforts = {}
        return connection

    def _read_saved_models(self) -> list[dict[str, Any]]:
        try:
            known = json.loads(self.models_file.read_text())
        except (OSError, ValueError):
            return []
        return [item for item in known if isinstance(item, dict) and item.get("id")]

    def _write_saved_models(self, options: list[dict[str, Any]]) -> None:
        if not options:
            return
        self.models_file.parent.mkdir(parents=True, exist_ok=True)
        self.models_file.write_text(json.dumps(options, ensure_ascii=False))

    async def refresh_models(self, force: bool = False) -> None:
        """Runs `agy models` to discover models and their thinking levels before any session starts."""
        if not self.installed() or not self.executable:
            return
        if not force and self.models_at and time.monotonic() - self.models_at < MODELS_SECONDS:
            return
        try:
            process = await asyncio.create_subprocess_exec(
                self.executable, "models", cwd=str(Path.home()), env=self.base_env(),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(process.communicate(), MODELS_TIMEOUT)
            except TimeoutError:
                return
            finally:
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
        except OSError:
            return
        if process.returncode != 0:
            message = (err or out).decode(errors="replace").lower()
            if "sign in" in message or "login" in message or "auth" in message:
                self.signed_in = False
            return
        parsed = parse_models(out.decode(errors="replace"))
        if parsed:
            self.signed_in = True
            self._write_saved_models(parsed)
        self.models_at = time.monotonic()

    async def list_models(self, refresh: bool = False) -> list[ModelInfo]:
        """agy's default model, then the models from `agy models` or the last session (with efforts)."""
        if self.installed() and (refresh or self.models_at == 0.0 or time.monotonic() - self.models_at > MODELS_SECONDS):
            await self.refresh_models(force=refresh)
        known = self._read_saved_models()
        models = [ModelInfo(id=DEFAULT_MODEL, name="agy の既定")]
        for item in known:
            model_id = str(item["id"])
            if model_id == DEFAULT_MODEL:
                continue
            efforts = order_efforts(item.get("efforts") or ())
            models.append(ModelInfo(id=model_id, name=str(item.get("name") or model_id),
                                    reasoning=True if efforts else None, efforts=efforts))
        return models

    def _record_config(self, session_id: str, config_options: list[Any], *, record_default: bool = False) -> None:
        model_opt = next((item for item in config_options if isinstance(item, dict) and item.get("id") == "model"), None)
        thought_opt = next((item for item in config_options if isinstance(item, dict) and item.get("id") == "thought_level"), None)
        if model_opt and model_opt.get("currentValue"):
            self.open_sessions[session_id] = str(model_opt["currentValue"])
        if thought_opt and thought_opt.get("currentValue"):
            current_effort = str(thought_opt["currentValue"])
            self.open_efforts[session_id] = current_effort
            if record_default and self.open_sessions.get(session_id):
                self.default_efforts[str(self.open_sessions[session_id])] = current_effort
        else:
            self.open_efforts[session_id] = None

    def remember_options(self, result: dict[str, Any]) -> None:
        self.signed_in = True
        session_id = result.get("sessionId")
        if session_id and isinstance(result.get("configOptions"), list):
            self._record_config(str(session_id), result["configOptions"], record_default=True)
        tier = (((result.get("_meta") or {}).get("antigravity") or {}).get("tier") or {}).get("name")
        if isinstance(tier, str) and tier.strip():
            self.tier = tier.strip()
            self._remember_plan(self.tier)
        options = model_options(result)
        if options:
            # Preserve per-model efforts learned earlier when session/new omits availableModels
            saved_efforts = {str(item["id"]): item.get("efforts") for item in self._read_saved_models()
                             if item.get("efforts")}
            merged = []
            for item in options:
                efforts = item.get("efforts") or saved_efforts.get(item["id"])
                entry = {"id": item["id"], "name": item["name"]}
                if efforts:
                    entry["efforts"] = list(order_efforts(efforts))
                merged.append(entry)
            self._write_saved_models(merged)

    def _remember_plan(self, plan: str) -> None:
        try:
            data = json.loads(self.usage_file.read_text())
        except (OSError, ValueError):
            data = {}
        if data.get("plan") == plan:
            return
        data["plan"] = plan
        self.usage_file.parent.mkdir(parents=True, exist_ok=True)
        self.usage_file.write_text(json.dumps(data, ensure_ascii=False))

    def usage(self) -> dict[str, Any] | None:
        """The last quota windows `agy -p /usage` reported, and when."""
        try:
            data = json.loads(self.usage_file.read_text())
        except (OSError, ValueError):
            return None
        windows = data.get("windows")
        if not isinstance(windows, list) or not windows:
            return None
        return {"plan": data.get("plan") or self.tier, "windows": windows}

    async def refresh_usage(self, force: bool = False) -> None:
        """Asks the CLI itself for quota usage (`agy -p /usage --output-format json`, no model call).

        Skipped unless `agy` is known to be signed in, because `/usage` starts a 60s interactive login prompt
        when logged out.
        """
        if not self.installed() or not self.executable:
            return
        if not force and self.usage_at and time.monotonic() - self.usage_at < USAGE_CACHE_SECONDS:
            return
        if self.signed_in is None:
            await self.refresh_models()
        if not self.signed_in:
            return
        try:
            process = await asyncio.create_subprocess_exec(
                self.executable, "-p", "/usage", "--output-format", "json",
                cwd=str(Path.home()), env=self.base_env(),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                out, _ = await asyncio.wait_for(process.communicate(), USAGE_SECONDS)
            except TimeoutError:
                return
            finally:
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
            if process.returncode != 0:
                return
            payload = json.loads(out.decode(errors="replace"))
        except (OSError, ValueError):
            return
        windows = parse_usage(payload, time.time())
        if not windows:
            return
        try:
            data = json.loads(self.usage_file.read_text())
        except (OSError, ValueError):
            data = {}
        data["windows"] = windows
        if self.tier:
            data["plan"] = self.tier
        self.usage_file.parent.mkdir(parents=True, exist_ok=True)
        self.usage_file.write_text(json.dumps(data, ensure_ascii=False))
        self.usage_at = time.monotonic()

    def schedule_usage_refresh(self) -> None:
        if not self.installed() or not self.signed_in:
            return
        self.refresh_pending = True
        if self.refreshing is None or self.refreshing.done():
            self.refreshing = asyncio.create_task(self.quiet_refresh())

    async def quiet_refresh(self) -> None:
        while self.refresh_pending:
            self.refresh_pending = False
            with contextlib.suppress(Exception):
                await self.refresh_usage(force=True)

    async def usage_ready(self, timeout: float = 15) -> None:
        task = self.refreshing
        if task is not None and not task.done():
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(task), timeout)

    def session_error(self, exc: AcpError) -> ProviderError:
        if exc.code == AUTH_REQUIRED or "auth" in (exc.message or "").lower():
            self.signed_in = False
            return ProviderError("auth", "agy にログインしていません。サーバーの端末で agy を起動してログインしてください")
        return super().session_error(exc)

    async def session(self, connection: AcpConnection, turn: Turn) -> tuple[str, str]:
        was_open = bool(turn.native_session and turn.native_session in self.open_sessions)
        session_id, prompt = await super().session(connection, turn)
        if not was_open and self.open_sessions.get(session_id) is None:
            # Resumed/loaded session: thought_level state is unknown until explicitly set
            self.open_efforts.pop(session_id, None)
        return session_id, prompt

    async def select_model(self, connection: AcpConnection, session_id: str, turn: Turn) -> None:
        if turn.model != DEFAULT_MODEL and self.open_sessions.get(session_id) != turn.model:
            try:
                res = await connection.call("session/set_config_option",
                                            {"sessionId": session_id, "configId": "model", "value": turn.model}, timeout=30)
            except AcpError as exc:
                raise ProviderError("not_found", f"{self.label} でこのモデルを使えません: {turn.model}") from exc
            options = res.get("configOptions") if isinstance(res, dict) else None
            if isinstance(options, list):
                self._record_config(session_id, options, record_default=True)
            else:
                self.open_sessions[session_id] = turn.model
                self.open_efforts.pop(session_id, None)

        current_model = self.open_sessions.get(session_id)
        desired = turn.effort
        if desired is None and current_model:
            default_effort = self.default_efforts.get(current_model)
            if default_effort and self.open_efforts.get(session_id) not in (None, default_effort):
                desired = default_effort
        if desired is not None and self.open_efforts.get(session_id) != desired:
            try:
                res = await connection.call("session/set_config_option",
                                            {"sessionId": session_id, "configId": "thought_level", "value": desired}, timeout=30)
            except AcpError as exc:
                if turn.effort is not None:
                    detail = f": {exc.message}" if exc.message else ""
                    raise ProviderError("bad_request", f"{self.label} で思考の深さ（{turn.effort}）を指定できません{detail}") from exc
                return
            options = res.get("configOptions") if isinstance(res, dict) else None
            if isinstance(options, list):
                self._record_config(session_id, options)
            else:
                self.open_efforts[session_id] = desired

    async def run(self, turn: Turn) -> AsyncIterator[Update]:
        try:
            async for update in super().run(turn):
                yield update
        finally:
            if turn.temporary:
                self.open_efforts = {sid: val for sid, val in self.open_efforts.items() if sid in self.open_sessions}
            self.schedule_usage_refresh()

    async def forget(self, native_session: str, cwd: Path) -> None:
        """agy has no command to delete a session: temporary conversations stay in agy's own history."""

    async def close(self) -> None:
        self.refresh_pending = False
        if self.refreshing is not None:
            if not self.refreshing.done():
                self.refreshing.cancel()
            await asyncio.gather(self.refreshing, return_exceptions=True)
        await super().close()

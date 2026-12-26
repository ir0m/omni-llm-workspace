"""Settings changed in the app. `.env` is the upper limit: the app can only make permissions stricter.

The overrides are applied to the shared Settings object in place, so every part of the app (the permission
policy, the agents, the project API) sees the effective value at once. The values `.env` gave are kept
separately as the limits.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from .config import Settings
from .engine.router import DEFAULT_PROFILE, PROFILES, TIERS
from .models import AppSetting

LEVELS = ("ask", "auto_edit", "auto")
OUTSIDE = ("deny", "ask", "mode")
# What the permission screen can change, and how "stricter" is measured (lower index is stricter)
ORDERED = {"omni_approval_default": LEVELS, "omni_approval_max": LEVELS,
           "omni_outside_read": OUTSIDE, "omni_outside_write": OUTSIDE}
SWITCHES = ("omni_allow_native_session_changes", "omni_allow_terminal", "omni_allow_file_edit", "omni_allow_compile", "omni_allow_shell", "omni_allow_network", "omni_allow_project_create", "omni_allow_git_clone",
            "omni_allow_claude_subscription", "omni_allow_opencode_free", "omni_allow_agy", "omni_allow_mcp",
            "omni_allow_mcp_stdio")
DENY_EXTRA = "omni_shell_deny_extra"
PERMISSIONS = "permissions"
MODEL_DEFAULTS = "model_defaults"
ROUTING = "routing_config"
SORTS = ("", "price", "throughput", "latency")


class SettingError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def read(session: Session, key: str, default: Any) -> Any:
    row = session.get(AppSetting, key)
    return row.value if row is not None and row.value is not None else default


def write(session: Session, key: str, value: Any) -> None:
    row = session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def env_value(env: Settings, field: str) -> Any:
    return getattr(env, field)


def check(env: Settings, overrides: dict[str, Any]) -> dict[str, Any]:
    """Only known fields, each no looser than `.env`. Returns the cleaned overrides."""
    clean: dict[str, Any] = {}
    for field, value in overrides.items():
        if value is None:
            continue
        if field in ORDERED:
            order = ORDERED[field]
            if value not in order:
                raise SettingError(field, f"{field} の値が正しくありません")
            if order.index(value) > order.index(env_value(env, field)):
                raise SettingError(field, f"{field.upper()} は .env の上限（{env_value(env, field)}）より緩くできません")
        elif field in SWITCHES:
            if not isinstance(value, bool):
                raise SettingError(field, f"{field} の値が正しくありません")
            if value and not env_value(env, field):
                raise SettingError(field, f"{field.upper()} は .env で無効です")
        elif field == DENY_EXTRA:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise SettingError(field, "拒否するコマンドの値が正しくありません")
            value = list(dict.fromkeys(item.strip() for item in value if item.strip() and "," not in item))
        else:
            raise SettingError(field, f"{field} は変更できません")
        clean[field] = value
    return clean


def apply(settings: Settings, env: Settings, overrides: dict[str, Any]) -> None:
    """Writes the effective values into the shared Settings object."""
    for field in (*ORDERED, *SWITCHES):
        setattr(settings, field, overrides.get(field, env_value(env, field)))
    # The default is never looser than the (possibly stricter) maximum
    if LEVELS.index(settings.omni_approval_default) > LEVELS.index(settings.omni_approval_max):
        settings.omni_approval_default = settings.omni_approval_max
    extra = [item for item in overrides.get(DENY_EXTRA, []) if item not in env.shell_deny()]
    settings.omni_shell_deny = ",".join([*env.shell_deny(), *extra])


def load(sessions, settings: Settings, env: Settings) -> None:
    with sessions() as session:
        overrides = read(session, PERMISSIONS, {})
    try:
        overrides = check(env, overrides)
    except SettingError:
        # .env became stricter than what was saved: fall back to .env rather than start looser
        overrides = {}
    apply(settings, env, overrides)
    with sessions() as session:
        apply_routing(settings, env, read(session, ROUTING, {}))


def permissions(settings: Settings, env: Settings, overrides: dict[str, Any]) -> dict[str, Any]:
    fields = (*ORDERED, *SWITCHES)
    return {"values": {field: getattr(settings, field) for field in fields},
            "limits": {field: env_value(env, field) for field in fields},
            "changed": sorted(field for field in overrides if field != DENY_EXTRA),
            "shell_deny_env": env.shell_deny(),
            "shell_deny_extra": [item for item in settings.shell_deny() if item not in env.shell_deny()],
            "projects_dir": str(env.omni_projects_dir)}


# --- Automatic routing and costs --------------------------------------------------------------------------

def _amount(field: str, value: Any, top: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= top:
        raise SettingError(field, f"{field} の値が正しくありません")
    return float(value)


def check_routing(env: Settings, values: dict[str, Any]) -> dict[str, Any]:
    """The routing settings as they are saved. The limits on money are no looser than `.env`."""
    clean: dict[str, Any] = {}
    for field, value in values.items():
        if value is None:
            continue
        if field == "profile":
            if not isinstance(value, str) or value not in PROFILES:
                raise SettingError(field, "ルーティングの方針が正しくありません")
        elif field in ("prefer_subscription", "prefer_local"):
            if not isinstance(value, bool):
                raise SettingError(field, f"{field} の値が正しくありません")
        elif field == "tiers":
            if not isinstance(value, dict) or not set(value) <= set(TIERS):
                raise SettingError(field, "難しさごとのモデルの指定が正しくありません")
            tiers = {}
            for tier, target in value.items():
                if target is None:
                    continue
                names = (target.get("provider"), target.get("model")) if isinstance(target, dict) else (None, None)
                if not all(isinstance(name, str) and 0 < len(name) <= 200 and name.isprintable() for name in names) or names[0] == "router":
                    raise SettingError(field, "難しさごとのモデルの指定が正しくありません")
                tiers[tier] = {"provider": names[0], "model": names[1]}
            value = tiers
        elif field == "openrouter_sort":
            if value not in SORTS:
                raise SettingError(field, "OpenRouter の優先順位が正しくありません")
        elif field == "openrouter_max_price":
            if not isinstance(value, dict) or set(value) != {"prompt", "completion"}:
                raise SettingError(field, "OpenRouter の単価の上限が正しくありません")
            value = {key: _amount(field, value[key], 999_999) for key in ("prompt", "completion")}
            if not all(value.values()):
                raise SettingError(field, "OpenRouter の単価の上限は 0 より大きくしてください")
            limit = env.openrouter_max_price()
            if limit and any(value[key] > limit[key] for key in limit):
                raise SettingError(field, f"OMNI_OPENROUTER_MAX_PRICE は .env の上限（入力 ${limit['prompt']:g}・出力 ${limit['completion']:g}）より緩くできません")
        elif field == "max_cost_usd":
            value = _amount(field, value, 1_000_000)
            limit = env.omni_run_max_cost_usd
            if limit and (not value or value > limit):
                raise SettingError(field, f"OMNI_RUN_MAX_COST_USD は .env の上限（${limit:g}）より緩くできません")
        else:
            raise SettingError(field, f"{field} は変更できません")
        clean[field] = value
    return clean


def apply_routing(settings: Settings, env: Settings, values: dict[str, Any]) -> None:
    """Writes the effective limits into the shared Settings. A limit that `.env` tightened since wins."""
    def tighter(own: float | None, limit: float | None) -> float | None:
        given = [value for value in (own, limit) if value]
        return min(given) if given else None

    settings.omni_run_max_cost_usd = tighter(values.get("max_cost_usd"), env.omni_run_max_cost_usd) or 0.0
    settings.omni_openrouter_sort = values.get("openrouter_sort", env.omni_openrouter_sort)
    own, limit = values.get("openrouter_max_price") or {}, env.openrouter_max_price() or {}
    price = [tighter(own.get(key), limit.get(key)) for key in ("prompt", "completion")]
    settings.omni_openrouter_max_price = ",".join(repr(float(value)) for value in price) if all(price) else ""


def routing(settings: Settings, env: Settings, values: dict[str, Any]) -> dict[str, Any]:
    return {"values": {"profile": values.get("profile", DEFAULT_PROFILE),
                       "prefer_subscription": values.get("prefer_subscription", True),
                       "prefer_local": values.get("prefer_local", False),
                       "tiers": {tier: (values.get("tiers") or {}).get(tier) for tier in TIERS},
                       "openrouter_sort": settings.omni_openrouter_sort,
                       "openrouter_max_price": settings.openrouter_max_price(),
                       "max_cost_usd": settings.omni_run_max_cost_usd},
            "limits": {"openrouter_max_price": env.openrouter_max_price(), "max_cost_usd": env.omni_run_max_cost_usd},
            "profiles": [{"id": key, "name": name, "description": text} for key, (name, text) in PROFILES.items()]}

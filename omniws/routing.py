"""Automatic routing in the app: gathers the models that can be used and asks engine/router.py to choose.

Everything it looks at is already here (model lists, prices, the plans' remaining quota, the text of the turn);
nothing is sent anywhere to decide. The service's own routers (`openrouter/auto`) are never chosen by it: they
run only when the user picks them.
"""

from __future__ import annotations

from typing import Any

from starlette.concurrency import run_in_threadpool

from . import app_settings
from .agents.opencode import FREE
from .engine import router
from .engine.router import ROUTER, Candidate, Need, NoRoute, Route, RoutingConfig
from .pricing import Price, as_listed, known, lookup

__all__ = ["ROUTER", "Need", "NoRoute", "Route", "candidates", "choose", "config", "answered", "entry", "is_open"]
# A graph calls these nodes differently, but they do the same work
ROLES = {"coder_verify": "coder", "fanout": "coder"}
# Services whose lists hold hundreds of models of every kind: only those with a known price are chosen by itself
LISTED = ("anthropic", "openai", "gemini", "openrouter")


async def config(state: Any) -> RoutingConfig:
    def read() -> dict[str, Any]:
        with state.sessions() as session:
            return app_settings.read(session, app_settings.ROUTING, {})
    values = await run_in_threadpool(read)
    return RoutingConfig(profile=values.get("profile", router.DEFAULT_PROFILE), prefer_subscription=values.get("prefer_subscription", True),
                         prefer_local=values.get("prefer_local", False),
                         tiers={tier: (target["provider"], target["model"]) for tier, target in (values.get("tiers") or {}).items() if target})


def _price(item: dict[str, Any], model: dict[str, Any]) -> Price | None:
    if model.get("price"):
        return Price(model["price"]["input"], model["price"]["output"])
    if item["id"] == "claude_code_api":  # the CLI names its models by the line only
        return lookup("anthropic", model["id"]) or lookup("anthropic", str(model["name"]).lower().replace(" ", "-").replace(".", "-"))
    return None


def is_open(provider: str, model: str, dynamic: bool = False) -> bool:
    """Whether the service itself decides which model answers. By name too: with OMNI_MODELS_* the list may not say it."""
    return dynamic or (provider == "openrouter" and model.lower().startswith(("openrouter/", "@preset/")))


def answered(state: Any, provider: str, model: str, usage: dict[str, Any] | None, others: list[str] | None = None) -> str:
    """The model that really answered. Only OpenRouter takes another one than it was asked for; elsewhere the name
    in a reply may be a dated one, or the path of a local file."""
    named = (usage or {}).get("resolvedModel")
    if provider != "openrouter" or not named:
        return model
    listing = state.registry.cache.get(provider)
    known_names = sorted((info.id for info in listing.models), key=lambda name: ":" in name) if listing else []
    return as_listed(str(named), [model, *(others or []), *known_names])


def _automatic(state: Any, item: dict[str, Any], model: dict[str, Any]) -> bool:
    """Whether the model may be chosen without the user having named it."""
    if item["id"] == FREE or is_open(item["id"], str(model["id"]), bool(model.get("dynamic"))) or str(model["id"]).endswith(":free"):
        return False  # free offers may use what they are sent; a router of the service decides on its own
    if item["id"] not in LISTED or state.settings.fixed_models(item["id"]):
        return True
    return bool(model.get("price")) and (item["id"] != "openrouter" or known(model["id"]))


async def candidates(state: Any, overview: list[dict[str, Any]] | None = None) -> list[Candidate]:
    if overview is None:
        from .api.executors import overview_of
        overview = await overview_of(state)
    found = []
    for item in overview:
        if not item["configured"] or item["id"] == ROUTER:
            continue
        agent = item["id"] in state.agents
        provider = None if agent else state.registry.get(item["id"])
        if agent:
            kinds = {"text", "image", *(["pdf"] if item["id"].startswith("claude_code") else [])}
        else:
            kinds = set(getattr(provider, "attachment_kinds", {"text"}))
        infos = {info.id: info for info in (await state.registry.models(item["id"])).models} if provider is not None else {}
        for model in item["models"]:
            info = infos.get(model["id"])
            found.append(Candidate(
                provider=item["id"], model=model["id"], name=model["name"], provider_label=item["label"], kind=item["kind"],
                modes=frozenset(item["modes"]), attachments=frozenset(kinds), vision=True if agent else model.get("vision"),
                tools=hasattr(provider, "tool_results") and (info is None or info.tools is not False),
                context_window=model.get("context_window"), efforts=tuple(model.get("efforts") or ()), price=_price(item, model),
                usage=item.get("usage"), automatic=_automatic(state, item, model),
                open=is_open(item["id"], str(model["id"]), bool(model.get("dynamic")))))
    return found


async def choose(state: Any, need: Need, profile: str | None = None) -> Route:
    """Raises NoRoute, whose message is for the user."""
    return router.choose(await candidates(state), need, await config(state), profile)


async def entry(state: Any, overview: list[dict[str, Any]]) -> dict[str, Any]:
    """The automatic routing as something a turn can be sent to; its "models" are the profiles."""
    settings = await config(state)
    named = set(settings.tiers.values())
    usable = [item for item in await candidates(state, overview) if item.automatic or item.key in named]
    modes = [mode for mode in ("chat", "code") if any(mode in item.modes for item in usable)]
    profiles = sorted(router.PROFILES, key=lambda name: name != settings.profile)  # the user's own first
    return {"id": ROUTER, "label": "自動ルーティング", "kind": "router", "configured": bool(modes), "setting": None, "error": None,
            "modes": modes, "code_via": None, "usage": None, "default": None, "note": "内容と費用から選びます",
            "models": [{"id": name, "name": router.PROFILES[name][0], "context_window": None, "max_output": None, "vision": None,
                        "reasoning": None, "efforts": []} for name in profiles]}

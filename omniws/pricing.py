"""List prices of API models, to estimate what a reply cost where the service doesn't say.

US dollars per one million tokens, from the services' own price pages (checked 2026-12-25):
https://platform.claude.com/docs/en/about-claude/pricing, https://developers.openai.com/api/docs/pricing,
https://aistudio.google.com/docs/pricing. A model that is not listed has no estimate; a price is never guessed.
OpenRouter is not here: it lists its prices itself and reports the cost of each reply.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from typing import Any


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float | None = None  # None: like other input
    cache_write: float | None = None
    # Prompts with more tokens than this cost `long` for the whole request
    long_from: int | None = None
    long: Price | None = None

    def to_dict(self) -> dict[str, float]:
        return {"input": self.input, "output": self.output}

    def blended(self) -> float:
        """One number to compare models by: a conversation reads more than it writes."""
        return (3 * self.input + self.output) / 4


def _claude(input: float, output: float, cache_read: float, **more: Any) -> Price:
    return Price(input, output, cache_read, input * 1.25, **more)


def _openai(input: float, output: float, cache_read: float | None, *, long: bool = True) -> Price:
    """More than 272K input tokens cost twice the input and one and a half times the output."""
    price = Price(input, output, cache_read)
    if not long:
        return price
    return replace(price, long_from=272_000, long=Price(input * 2, output * 1.5, cache_read * 2 if cache_read is not None else None))


PRICES: dict[str, dict[str, Price]] = {
    "anthropic": {
        "claude-fable-5-2": _claude(8, 40, 0.20), "claude-mythos-5-2": _claude(8, 40, 0.20),
        "claude-fable-5-1": _claude(10, 50, 0.25), "claude-fable-5": _claude(10, 50, 1.00),
        "claude-opus-5-6": _claude(4, 20, 0.20), "claude-opus-5-5": _claude(4, 20, 0.20),
        "claude-opus-5": _claude(5, 25, 0.50), "claude-opus-4-8": _claude(5, 25, 0.50),
        "claude-opus-4-7": _claude(5, 25, 0.50), "claude-opus-4-6": _claude(5, 25, 0.50),
        "claude-sonnet-5-6": _claude(2, 10, 0.10), "claude-sonnet-5-5": _claude(2, 10, 0.10),
        "claude-sonnet-5": _claude(2, 10, 0.20), "claude-sonnet-4-6": _claude(3, 15, 0.30),
        "claude-haiku-5-5": _claude(0.10, 0.50, 0.01, long_from=100_000, long=_claude(0.50, 2.50, 0.05)),
        "claude-haiku-4-5": _claude(1, 5, 0.10),
    },
    "openai": {
        "gpt-6.3-astra": _openai(8, 40, 0.40), "gpt-6.2-astra": _openai(8, 40, 0.40), "gpt-6-astra": _openai(10, 50, 1.00),
        "gpt-6.2-sol": _openai(2, 10, 0.10), "gpt-6.1-sol": _openai(2, 10, 0.10), "gpt-6-sol": _openai(2, 10, 0.20),
        "gpt-6.1-terra": _openai(1, 5, 0.05), "gpt-6-luna": _openai(0.10, 0.50, 0.01),
        "gpt-5.6-sol": _openai(5, 30, 0.50), "gpt-5.6-terra": _openai(2, 12, 0.20), "gpt-5.6-luna": _openai(0.20, 1.20, 0.02),
        "gpt-5.5": _openai(5, 30, 0.50), "gpt-5.5-pro": _openai(30, 180, None),
        "gpt-5.4": _openai(2.50, 15, 0.25), "gpt-5.4-pro": _openai(30, 180, None),
        "gpt-5.4-mini": _openai(0.75, 4.50, 0.075, long=False), "gpt-5.4-nano": _openai(0.20, 1.25, 0.02, long=False),
        "gpt-5.2": _openai(1.75, 14, 0.175, long=False), "gpt-5.1": _openai(1.25, 10, 0.125, long=False),
    },
    "gemini": {
        "gemini-4-carbon": Price(4, 20, 0.20), "gemini-4-neon": Price(3, 15, 0.15), "gemini-4-hydrogen": Price(1.50, 7.50, 0.075),
        "gemini-3.8-flash": Price(0.75, 3.75, 0.075), "gemini-3.6-flash": Price(0.75, 3.75, 0.075),
        "gemini-3.5-flash-lite": Price(0.30, 2.50, 0.03),
        "gemini-3.1-pro-preview": Price(2, 12, 0.20, long_from=200_000, long=Price(4, 18, 0.40)),
        "gemini-3.1-flash-lite": Price(0.25, 1.50, 0.025), "gemini-3-flash-preview": Price(0.50, 3, 0.05),
        "gemini-2.5-flash-lite": Price(0.10, 0.40, 0.01),
    },
}
# Announced changes: (provider, model) -> from this day on
CHANGES: dict[tuple[str, str], tuple[date, Price]] = {
    ("gemini", "gemini-3.8-flash"): (date(2027, 1, 1), Price(1.50, 7.50, 0.15)),
    ("gemini", "gemini-3.6-flash"): (date(2027, 1, 1), Price(1.50, 7.50, 0.15)),
}
# The same model, named with the day it was made
_DATED = re.compile(r"-(?:\d{4}-\d{2}-\d{2}|\d{8})$")


def base_name(model: str) -> str:
    """One name for a model however it is reached: no vendor in front, no date or variant behind."""
    name = model.strip().lower().removeprefix("models/").rsplit("/", 1)[-1].split(":", 1)[0]
    return _DATED.sub("", name).replace(".", "-")


def as_listed(answered_by: str, names: Iterable[str]) -> str:
    """The name to ask for the model that answered: one of `names` where it is the same model of the same vendor
    (the service may add a date, or leave a variant such as `:free` out), else what the service called it."""
    def plain(name: str) -> tuple[str, str]:
        return name.lower().rpartition("/")[0], base_name(name)
    listed = list(names)
    if answered_by in listed:
        return answered_by
    return next((name for name in listed if plain(name) == plain(answered_by)), answered_by)


def lookup(provider: str, model: str, today: date | None = None) -> Price | None:
    name = _DATED.sub("", model.strip().lower().removeprefix("models/"))
    price = PRICES.get(provider, {}).get(name)
    change = CHANGES.get((provider, name))
    return change[1] if change and (today or date.today()) >= change[0] else price


def known(model: str) -> bool:
    """Whether a model behind another service (OpenRouter) is one of those above."""
    name = base_name(model)
    return any(name == base_name(item) for models in PRICES.values() for item in models)


def cost(price: Price | None, *, uncached: int = 0, output: int = 0, cache_read: int = 0, cache_write: int = 0) -> float | None:
    """What a request cost by the list. `uncached` leaves out what was read from or written to a cache."""
    if price is None or not (uncached or output or cache_read or cache_write):
        return None
    if price.long is not None and price.long_from is not None and uncached + cache_read + cache_write > price.long_from:
        price = price.long
    read = price.input if price.cache_read is None else price.cache_read
    write = price.input if price.cache_write is None else price.cache_write
    return (uncached * price.input + output * price.output + cache_read * read + cache_write * write) / 1_000_000

"""Text resources (bot/texts/*.toml) and feature dictionaries (ml/dictionaries/*.toml)."""
from __future__ import annotations

import re

import tomllib
from functools import lru_cache

from app.config import ROOT


@lru_cache(maxsize=4)
def texts(lang: str) -> dict:
    lang = "uz" if lang == "uz" else "ru"
    return tomllib.loads((ROOT / "app" / "bot" / "texts" / f"{lang}.toml").read_text(encoding="utf-8"))


def t(lang: str, section: str, key: str, **kw) -> str:
    val = texts(lang).get(section, {}).get(key) or texts("ru").get(section, {}).get(key, key)
    return val.format(**kw) if kw else val


@lru_cache(maxsize=1)
def dictionaries() -> dict:
    """{'features': {name: [phrases]}, 'schemes': {code: [phrases]}} merged RU + UZ."""
    merged: dict = {"features": {}, "schemes": {}}
    for lang in ("ru", "uz"):
        raw = tomllib.loads((ROOT / "ml" / "dictionaries" / f"{lang}.toml").read_text(encoding="utf-8"))
        for sec in ("features", "schemes"):
            for k, v in raw.get(sec, {}).items():
                merged[sec].setdefault(k, []).extend(p.lower() for p in v)
    return merged


@lru_cache(maxsize=256)
def _phrase_re(phrases: tuple[str, ...]) -> re.Pattern:
    alts = sorted({p for p in phrases if p}, key=len, reverse=True)
    return re.compile(r"(?<![\w'])(?:" + "|".join(map(re.escape, alts)) + ")") if alts else re.compile(r"(?!x)x")


def hits(text_norm: str, phrases: list[str]) -> int:
    """Number of distinct phrases found, each starting at a word boundary (stems may continue the word)."""
    return len(set(_phrase_re(tuple(phrases)).findall(text_norm or "")))

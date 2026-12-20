"""Brand registry (data/brands.toml) and domains that must never glue campaigns."""
from __future__ import annotations

import re
import tomllib
from functools import lru_cache

from app.config import ROOT

# Shared platforms / shorteners: their registrable domain says nothing about a campaign.
PLATFORM_DOMAINS = {
    "bit.ly", "tinyurl.com", "cutt.ly", "clck.ru", "goo.su", "is.gd", "t.ly", "rb.gy", "u.to",
    "vk.cc", "shorturl.at", "ow.ly", "buff.ly", "tiny.cc", "s.id", "shorturl.asia", "qps.ru",
    "google.com", "goo.gl", "forms.gle", "g.co", "telegra.ph", "t.me", "telegram.org",
    "telegram.me", "wa.me", "whatsapp.com", "instagram.com", "facebook.com", "fb.com",
    "youtube.com", "youtu.be", "vk.com", "ok.ru", "tiktok.com", "x.com", "twitter.com",
    "apple.com", "microsoft.com", "mail.ru", "yandex.ru", "ya.ru", "gmail.com", "olx.uz",
    "uzum.uz", "dropbox.com", "mega.nz", "mediafire.com", "github.com",
}
SHORTENERS = {
    "bit.ly", "tinyurl.com", "cutt.ly", "clck.ru", "goo.su", "is.gd", "t.ly", "rb.gy", "u.to",
    "vk.cc", "shorturl.at", "ow.ly", "buff.ly", "tiny.cc", "s.id", "shorturl.asia", "qps.ru",
    "goo.gl", "forms.gle",
}
_SUFFIX = r"(?:da|dan|ga|ni|ning|dagi|lik|ka|ki|dа)?"


@lru_cache(maxsize=1)
def brands() -> dict[str, dict]:
    raw = tomllib.loads((ROOT / "data" / "brands.toml").read_text(encoding="utf-8"))
    out = {}
    for key, val in raw.items():
        names = [n.lower() for n in val.get("names", [])]
        pat = re.compile(r"(?<![\w])(?:" + "|".join(re.escape(n) for n in names) + r")" + _SUFFIX + r"(?![\w])")
        out[key] = {"names": names, "domains": [d.lower() for d in val.get("domains", [])], "re": pat}
    return out


@lru_cache(maxsize=1)
def official_domains() -> dict[str, str]:
    """official registrable/host -> brand key."""
    return {d: k for k, v in brands().items() for d in v["domains"]}


def match_brands(text_norm: str) -> list[str]:
    return [k for k, v in brands().items() if v["re"].search(text_norm)]

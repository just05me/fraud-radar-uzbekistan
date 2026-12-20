"""Threat feeds: URLhaus, OpenPhish (urls/hosts), MalwareBazaar (sha256). Files in data/feeds/."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.config import DATA

log = logging.getLogger("feeds")

SOURCES = {
    "urlhaus": "https://urlhaus.abuse.ch/downloads/text_online/",
    "openphish": "https://openphish.com/feed.txt",
    "malwarebazaar": "https://bazaar.abuse.ch/export/txt/sha256/recent/",
}


def _host(u: str) -> str:
    try:
        return (urlsplit(u if "://" in u else "http://" + u).hostname or "").lower()
    except ValueError:
        return ""


class Feeds:
    def __init__(self) -> None:
        self.urls: set[str] = set()
        self.hosts: set[str] = set()
        self.sha256: set[str] = set()
        self.updated: dict[str, float] = {}

    def load(self, folder: Path | None = None) -> None:
        folder = folder or DATA / "feeds"
        urls, hosts, hashes = set(), set(), set()
        for name in ("urlhaus", "openphish"):
            p = folder / f"{name}.txt"
            if not p.is_file():
                continue
            self.updated[name] = p.stat().st_mtime
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                urls.add(line.lower().rstrip("/"))
                h = _host(line)
                if h:
                    hosts.add(h)
        p = folder / "malwarebazaar.txt"
        if p.is_file():
            self.updated["malwarebazaar"] = p.stat().st_mtime
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip().lower()
                if len(line) == 64 and not line.startswith("#"):
                    hashes.add(line)
        self.urls, self.hosts, self.sha256 = urls, hosts, hashes
        log.info("feeds loaded: %d urls, %d hosts, %d hashes", len(urls), len(hosts), len(hashes))

    def has_url(self, url: str) -> bool:
        return url.lower().rstrip("/") in self.urls

    def has_host(self, host: str) -> bool:
        return bool(host) and host.lower() in self.hosts

    def has_hash(self, sha: str) -> bool:
        return bool(sha) and sha.lower() in self.sha256

    def age_hours(self) -> float | None:
        if not self.updated:
            return None
        return round((time.time() - min(self.updated.values())) / 3600, 1)


feeds = Feeds()


async def refresh(folder: Path | None = None) -> dict[str, str]:
    folder = folder or DATA / "feeds"
    folder.mkdir(parents=True, exist_ok=True)
    status = {}
    import os

    auth = os.environ.get("ABUSECH_AUTH_KEY", "")
    async with httpx.AsyncClient(timeout=40, follow_redirects=True, headers={"User-Agent": "FraudRadar/1.0 (hackathon prototype)"}) as client:
        for name, url in SOURCES.items():
            try:
                hdr = {"Auth-Key": auth} if auth and "abuse.ch" in url else {}
                r = await client.get(url, headers=hdr)
                body = r.text
                if r.status_code == 200 and len(body) > 100 and "<html" not in body[:500].lower():
                    tmp = folder / f".{name}.tmp"
                    tmp.write_text(body, encoding="utf-8")
                    tmp.replace(folder / f"{name}.txt")
                    status[name] = f"ok {len(body.splitlines())} lines"
                else:
                    status[name] = f"skip http {r.status_code}"
            except httpx.HTTPError as e:
                status[name] = f"error {type(e).__name__}"
    feeds.load(folder)
    log.info("feeds refresh: %s", status)
    return status

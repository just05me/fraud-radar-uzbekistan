"""Public Telegram channels via the web preview t.me/s/<channel>: archive (?before=) and new posts.

No Telegram account and no API keys. Only posts that look like fraud warnings become signals (source='channel');
every seen post is remembered in channel_post so nothing is analysed twice.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import tomllib
from datetime import datetime

import httpx
from selectolax.lexbor import LexborHTMLParser

from app.config import DATA, settings
from app.core.types import SignalInput

log = logging.getLogger("ingest.channels")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
FRAUD_HINT = re.compile(
    r"firib|фириб|мошен|aldov|алдов|aldan|алдан|kiberjinoy|киберж|kiber.?xavf|phish|фишинг|soxta|сохта|поддел|"
    r"karta ma'lumot|карт[аыу] |sms.?kod|смс.?код|parol|пароль|\.apk|apk |havola|ссылк|investitsiya|инвестиц|"
    r"oldindan to'lov|предоплат|lotereya|лотере|yutuq|выигрыш|bonus|бонус|kredit|кредит",
    re.I)
QUOTE_RE = re.compile(r"[«“\"]([^«»“”\"]{40,800})[»”\"]")


def channels() -> list[dict]:
    p = DATA / "channels.toml"
    if not p.is_file():
        return []
    return [c for c in tomllib.loads(p.read_text(encoding="utf-8")).get("channel", []) if c.get("enabled", True)]


def parse(html: str, channel: str) -> list[dict]:
    tree = LexborHTMLParser(html)
    posts = []
    for m in tree.css("div.tgme_widget_message"):
        ref = m.attributes.get("data-post") or ""
        if "/" not in ref:
            continue
        try:
            pid = int(ref.rsplit("/", 1)[1])
        except ValueError:
            continue
        node = m.css_first(".tgme_widget_message_text")
        text = node.text(separator="\n", strip=True) if node else ""
        tm = m.css_first("time[datetime]")
        ts = 0
        if tm:
            try:
                ts = int(datetime.fromisoformat(tm.attributes["datetime"]).timestamp())
            except (KeyError, ValueError):
                ts = 0
        links = [a.attributes.get("href") or "" for a in (node.css("a") if node else [])]
        posts.append({"channel": channel, "post_id": pid, "ts": ts, "text": text, "links": links,
                      "url": f"https://t.me/{channel}/{pid}"})
    return posts


def quote(text: str) -> str | None:
    """The scam message itself when the post quotes it; the longest quote wins."""
    found = [q.strip() for q in QUOTE_RE.findall(text or "")]
    return max(found, key=len) if found else None


def looks_relevant(text: str) -> bool:
    return bool(text) and len(text) >= 40 and bool(FRAUD_HINT.search(text))


async def fetch(client: httpx.AsyncClient, channel: str, before: int | None = None) -> list[dict]:
    url = f"https://t.me/s/{channel}" + (f"?before={before}" if before else "")
    r = await client.get(url)
    r.raise_for_status()
    return parse(r.text, channel)


async def ingest_posts(state, posts: list[dict]) -> int:
    """Store every post; analyse relevant ones as channel signals. Returns new signals."""
    made = 0
    for p in sorted(posts, key=lambda x: (x["ts"], x["post_id"])):
        if await state.repo.post_exists(p["channel"], p["post_id"]):
            continue
        q = quote(p["text"])
        sid = None
        if looks_relevant(p["text"]):
            body = q or p["text"]
            extra = " ".join(l for l in p["links"] if l and "t.me/" not in l and l not in body)
            inp = SignalInput(source="channel", channel=p["channel"], ts=p["ts"] or int(time.time()), raw_type="text",
                              text=(body + ("\n" + extra if extra else ""))[:5000], reporter_id=None,
                              ext_ref=f"tg:{p['channel']}:{p['post_id']}")
            try:
                sid, _ = await state.ingest(inp)
                made += 1 if sid else 0
            except Exception:  # noqa: BLE001 - one bad post must not stop the import
                log.exception("post failed %s/%s", p["channel"], p["post_id"])
        await state.repo.insert_post(p["channel"], p["post_id"], p["ts"], p["text"][:8000], p["url"], q, sid)
    await state.repo.commit()
    return made


async def archive(state, pages: int | None = None) -> int:
    pages = pages or settings.c("ingest", "archive_pages", 12)
    pause = settings.c("ingest", "pause_sec", 2)
    total = 0
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA}, follow_redirects=True) as client:
        for ch in channels():
            name = ch["username"]
            before = await state.repo.min_post_id(name) or None
            for _ in range(ch.get("archive_pages", pages)):
                try:
                    posts = await fetch(client, name, before)
                except httpx.HTTPError as e:
                    log.warning("archive %s: %s", name, e)
                    break
                if not posts:
                    break
                total += await ingest_posts(state, posts)
                before = min(p["post_id"] for p in posts)
                if before <= 1:
                    break
                await asyncio.sleep(pause)
            log.info("archive %s done, signals so far %d", name, total)
    return total


async def poll_new(state) -> int:
    """Scheduler job: newest page of every channel (each poll sees posts newer than the last stored id)."""
    total = 0
    async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA}, follow_redirects=True) as client:
        for ch in channels():
            try:
                posts = await fetch(client, ch["username"])
            except httpx.HTTPError as e:
                log.warning("poll %s: %s", ch["username"], e)
                continue
            last = await state.repo.max_post_id(ch["username"]) or 0
            total += await ingest_posts(state, [p for p in posts if p["post_id"] > last])
    if total:
        log.info("poll: %d new channel signals", total)
    return total

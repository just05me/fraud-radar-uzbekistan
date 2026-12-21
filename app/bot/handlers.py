"""Telegram bot (aiogram 3): check signals, profile, subscription, warnings delivery and the full web parity:
public screens (campaigns, regions, metrics, open data) and the analyst panel (login, filters/search,
campaign card/actions, warnings queue, action log, exports) through inline keyboards."""
from __future__ import annotations

import asyncio
import csv
import hashlib
import html
import io
import json
import logging
import math
import re
import time

import bcrypt
import orjson
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, MenuButtonWebApp, Message, ReplyKeyboardMarkup, Update, WebAppInfo)

from app.config import ARTIFACTS, DATA, settings
from app.core.schemes_catalog import build_check_details
from app.core.texts import t
from app.core.types import AGE_GROUPS, FRAUD_SCHEMES, REGIONS, AnalysisResult, SignalInput
from app.warnings.service import sanitize
from app.web.common import FEATURE_LABEL, TYPE_LABEL, ago, brand as brand_name, dt, loads, nf, pct

log = logging.getLogger("bot")
router = Router()
BOT: Bot | None = None
DP: Dispatcher | None = None
STATE = None
_tasks: set[asyncio.Task] = set()
_poll_task: asyncio.Task | None = None

EMOJI = {"A": "🟢", "B": "🟡", "C": "🔴", "N": "⚪"}
AUTH: dict[int, dict] = {}
AWAIT: dict[int, dict] = {}
UI: dict[int, dict] = {}
LOGIN_FAILS: dict[int, list[float]] = {}
AUTH_TTL = 12 * 3600
AWAIT_TTL = 600
LOGIN_WINDOW = 15 * 60
LOGIN_MAX = 5
EXPORT_TYPES = ("phone", "card", "domain", "url", "handle", "apk_hash")
PAGE = 5
SIG_PAGE = 5
DAILY_ROWS = 45
GRAPH_INDS = 25
TG_LIMIT = 4096  # Telegram refuses longer messages: the edit fails and the button seems dead
IND_PAGE = 10
LOG_PAGE = 10
HIST_PAGE = 8
STATUS_CODES = ("new", "active", "quiet", "resumed")
SOURCE_CODES = ("citizen", "channel", "dataset", "synthetic", "legit")
SORT_CODES = ("last", "growth", "signals", "first")
WARN_KEY = {"queued": "warn_queued", "sent": "warn_sent", "rejected": "warn_rejected", "recalled": "warn_recalled"}
VERDICT_KEY = {"real": "verdict_real", "false": "verdict_false", "unchecked": "verdict_unchecked"}
VERDICT_CODES = ("unchecked", "real", "false")


def reporter_id(user_id: int) -> str:
    return hashlib.sha256(f"{settings.reporter_salt}:{user_id}".encode()).hexdigest()[:32]


async def user_lang(user) -> str:
    r = await STATE.repo.get_reporter(reporter_id(user.id))
    if r and r["lang"] in ("ru", "uz"):
        return r["lang"]
    return "uz" if (user.language_code or "").startswith("uz") else "ru"


def kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=a, callback_data=b) for a, b in row] for row in rows])


def ikb(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def lang_kb() -> InlineKeyboardMarkup:
    return kb([[("O'zbekcha", "lang:uz"), ("Русский", "lang:ru")]])


def webapp_kb(lang: str) -> InlineKeyboardMarkup | None:
    if not settings.domain:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(lang, "ui", "open_app"),
                                                                       web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))]])


def esc(v) -> str:
    return html.escape("" if v is None else str(v), quote=False)


def clip(v, n: int = 60) -> str:
    s = str(v or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def status_label(lang: str, st: str | None) -> str:
    return t(lang, "shell", "st_" + st) if st in STATUS_CODES else (st or "-")


def source_label(lang: str, k: str) -> str:
    return t(lang, "shell", "src_" + k) if k in SOURCE_CODES else k


def source_keys(c) -> list[str]:
    out = [k for k, v in loads(c["sources"], {}).items() if k != "citizen" and v]
    if "synthetic" in out:
        out.remove("synthetic")
        out.insert(0, "synthetic")
    return out


def source_badges(lang: str, c) -> list[str]:
    return [source_label(lang, k) for k in source_keys(c)]


def verdict_label(lang: str, v: str) -> str:
    return t(lang, "bot", VERDICT_KEY.get(v, "verdict_unchecked"))


def warn_state(lang: str, st: str) -> str:
    return t(lang, "bot", WARN_KEY.get(st, "warn_queued"))


def warn_mode(lang: str, mode: str) -> str:
    return t(lang, "bot", "warn_mode_auto" if mode == "auto" else "warn_mode_analyst")


def lang_name(lang: str, code: str) -> str:
    if code == "ru":
        return "RU"
    if code == "uz_lat":
        return "UZ lat"
    if code == "uz_cyr":
        return t(lang, "shell", "lang_uz_cyr")
    if code == "mixed":
        return t(lang, "shell", "lang_mixed")
    return t(lang, "shell", "lang_other")


def auth(uid: int) -> dict | None:
    s = AUTH.get(uid)
    if not s:
        return None
    if time.time() - s.get("ts", 0) > AUTH_TTL:
        AUTH.pop(uid, None)
        return None
    return s


def scope_of(sess: dict | None) -> list[str] | None:
    if not sess:
        return None
    return (sess.get("brands") or []) if sess.get("kind") == "bank" else None


def set_await(uid: int, **data) -> None:
    AWAIT[uid] = {"ts": time.time(), **data}


def get_await(uid: int) -> dict | None:
    a = AWAIT.get(uid)
    if a and time.time() - a.get("ts", 0) > AWAIT_TTL:
        AWAIT.pop(uid, None)
        return None
    return a


def clear_await(uid: int) -> None:
    AWAIT.pop(uid, None)


def default_camp() -> dict:
    return {"status": "live", "scheme": "", "source": "", "verdict": "", "sort": "last", "q": "", "page": 0}


def camp_state(uid: int, reset: bool = False) -> dict:
    u = UI.setdefault(uid, {})
    if reset or "camp" not in u:
        u["camp"] = default_camp()
    return u["camp"]


REPLY_KEYS = (("nav_check", "check"), ("nav_schemes", "schemes"), ("nav_more", "more"))
ALL_REPLY_KEYS = (("nav_check", "check"), ("nav_schemes", "schemes"), ("nav_campaigns", "campaigns"),
                  ("nav_regions", "regions"), ("nav_metrics", "metrics"), ("nav_more", "more"))
BOT_MENU_KEYS = (("btn_check", "check"), ("btn_schemes", "schemes"), ("btn_campaigns", "campaigns"),
                 ("btn_regions", "regions"), ("btn_metrics", "metrics"), ("btn_more", "more"))


def reply_menu_kb(lang: str) -> ReplyKeyboardMarkup:
    labels = [t(lang, "shell", key) for key, _ in REPLY_KEYS]
    rows = [labels[0:2], labels[2:3]]
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
                               resize_keyboard=True, is_persistent=True)


def reply_menu_map() -> dict[str, str]:
    out: dict[str, str] = {}
    for lang in ("ru", "uz"):
        for key, code in ALL_REPLY_KEYS:
            out[t(lang, "shell", key)] = code
        for key, code in BOT_MENU_KEYS:
            out[t(lang, "bot", key)] = code
    return out


async def ensure_reply_menu(m: Message, lang: str) -> None:
    uid = m.from_user.id
    u = UI.setdefault(uid, {})
    if u.get("menu_kb") == lang:
        return
    u["menu_kb"] = lang
    await m.answer(t(lang, "bot", "menu_bottom"), reply_markup=reply_menu_kb(lang))


def main_menu_kb(lang: str, sess: dict | None = None) -> InlineKeyboardMarkup:
    rows = kb([
        [(t(lang, "bot", "btn_check"), "m:check"), (t(lang, "bot", "btn_schemes"), "m:schemes")],
    ]).inline_keyboard
    if sess:
        rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_campaigns"), callback_data="m:camp"),
                     InlineKeyboardButton(text=t(lang, "bot", "btn_queue"), callback_data="m:queue")])
        rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_regions"), callback_data="m:reg"),
                     InlineKeyboardButton(text=t(lang, "bot", "btn_metrics"), callback_data="m:met")])
        rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_log"), callback_data="m:log")])
    rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_more"), callback_data="m:more")])
    if settings.domain:
        rows.append([InlineKeyboardButton(text=t(lang, "ui", "open_app"),
                                          web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))])
    return ikb(rows)


def cancel_kb(lang: str, data: str = "m:cancel") -> InlineKeyboardMarkup:
    return kb([[(t(lang, "bot", "cancel"), data)]])


def back_menu_kb(lang: str) -> InlineKeyboardMarkup:
    return kb([[(t(lang, "bot", "btn_menu"), "m:home")]])


def format_result(res: AnalysisResult, lang: str) -> str:
    e = esc
    if res.status == "failed":
        if res.error == "extract_unavailable":
            return t(lang, "ui", "forward_text")
        if res.error == "unsupported":
            return t(lang, "ui", "unsupported")
        msg = t(lang, "ui", "failed")
        if res.extracted_text:
            msg += f"\n\n<i>{e(t(lang, 'ui', 'extracted'))}:</i> {e(res.extracted_text[:400])}"
        return msg
    if res.level == "N":
        msg = f"{EMOJI['N']} <b>{e(t(lang, 'level', 'N'))}</b>\n{e(t(lang, 'ui', 'insufficient_hint'))}"
        if res.extracted_text.strip():
            msg += f"\n\n<i>{e(t(lang, 'ui', 'extracted'))}:</i> {e(res.extracted_text[:300])}"
        return msg
    d = build_check_details(res, lang)
    lines = [
        f"{EMOJI[res.level]} <b>{e(d['status_label'])}</b>",
        f"{e(t(lang, 'bot', 'check_category'))}: {e(d['category_label'])}",
    ]
    if d["detected_signs"]:
        lines.append(f"\n<b>{e(t(lang, 'bot', 'check_detected'))}</b>")
        for s in d["detected_signs"][:5]:
            lines.append(f"- {e(s)}")
    if d["indicators"]:
        lines.append(f"\n<b>{e(t(lang, 'bot', 'check_indicators'))}</b>")
        for ind in d["indicators"][:6]:
            lines.append(f"- {e(ind['label'])}: {e(ind['value'])}")
    sim = str(d["similar_count"]) if d["similar_count"] > 0 else t(lang, "bot", "check_none")
    camp = d["campaign_info"]["text"] if d["campaign_info"] else t(lang, "bot", "check_none")
    lines.append(f"\n{e(t(lang, 'bot', 'check_similar'))}: {e(sim)}")
    lines.append(f"{e(t(lang, 'bot', 'check_campaigns'))}: {e(camp)}")
    if res.apk:
        dang = ", ".join(res.apk.get("dangerous") or []) or "-"
        lines.append(f"APK: {e(res.apk.get('package') or '?')} · {e(dang)}")
    if d["recommendations"]:
        lines.append(f"\n<b>{e(t(lang, 'bot', 'check_recs'))}</b>")
        for rec in d["recommendations"][:4]:
            lines.append(f"- {e(rec)}")
    lines.append(f"\n<i>{e(d['disclaimer'])}</i>")
    return "\n".join(lines)


def result_kb(res: AnalysisResult, lang: str) -> InlineKeyboardMarkup:
    d = build_check_details(res, lang)
    rows: list[list[InlineKeyboardButton]] = []
    if d["scheme_id"]:
        rows.append([btn(t(lang, "bot", "scheme_more_btn"), f"s:v:{d['scheme_id']}")])
    rows.append([btn(t(lang, "ui", "again"), "m:check")])  # the check itself is the report: it is already stored
    return ikb(rows)


async def build_input(m: Message, lang: str) -> SignalInput | str:
    text = m.text or m.caption or ""
    file_id = mime = fname = None
    size, duration = 0, 0
    raw_type = "text"
    if m.photo:
        ph = m.photo[-1]
        file_id, size, mime, raw_type = ph.file_id, ph.file_size or 0, "image/jpeg", "image"
    elif m.document:
        d = m.document
        file_id, size, mime, fname = d.file_id, d.file_size or 0, d.mime_type, d.file_name
        low = (fname or "").lower()
        raw_type = "apk" if low.endswith(".apk") else ("image" if (mime or "").startswith("image/") else "audio" if (mime or "").startswith(("audio/", "video/")) else "text")
    elif m.voice:
        file_id, size, mime, duration, raw_type = m.voice.file_id, m.voice.file_size or 0, m.voice.mime_type or "audio/ogg", m.voice.duration, "audio"
    elif m.audio:
        file_id, size, mime, duration, raw_type = m.audio.file_id, m.audio.file_size or 0, m.audio.mime_type or "audio/mpeg", m.audio.duration, "audio"
    elif m.video_note:
        file_id, size, mime, duration, raw_type = m.video_note.file_id, m.video_note.file_size or 0, "video/mp4", m.video_note.duration, "audio"
    elif m.video:
        file_id, size, mime, duration, raw_type = m.video.file_id, m.video.file_size or 0, m.video.mime_type or "video/mp4", m.video.duration, "audio"
    data = None
    if file_id:
        if size > settings.c("limits", "bot_file_mb", 20) * 1024 * 1024:
            return t(lang, "ui", "too_big", url=settings.base_url + "/")
        if duration and duration > settings.c("limits", "audio_seconds", 180):
            return t(lang, "ui", "too_long")
        buf = await BOT.download(file_id)
        data = buf.read() if buf else None
    elif not text.strip():
        return t(lang, "ui", "unsupported")
    return SignalInput(source="citizen", channel="bot", ts=int(time.time()), raw_type=raw_type, text=text,
                       file_bytes=data, mime=mime, reporter_id=reporter_id(m.from_user.id), ui_lang=lang, filename=fname)


def fit(text: str) -> str:
    """Last guard for the 4096-character limit: cut at a line break (every line of our screens closes its own tags)."""
    if len(text) <= TG_LIMIT:
        return text
    cut = text.rfind("\n", 0, TG_LIMIT - 8)
    return text[:cut if cut > 0 else TG_LIMIT - 8].rstrip() + "\n…"


async def safe_edit(cq: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await cq.message.edit_text(fit(text), reply_markup=markup, disable_web_page_preview=True)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            log.warning("edit failed: %s", e)


async def send_doc(chat_id: int, filename: str, data: bytes | str, caption: str | None = None) -> None:
    if not BOT:
        return
    raw = data.encode("utf-8") if isinstance(data, str) else data
    try:
        await BOT.send_document(chat_id, BufferedInputFile(raw, filename=filename), caption=caption[:1024] if caption else None)
    except TelegramBadRequest as e:
        log.warning("send_document failed: %s", e)


def text_or(lang: str, section: str, key: str, fallback: str) -> str:
    v = t(lang, section, key)
    return fallback if v == key else v


def type_label(lang: str, k: str) -> str:
    return text_or(lang, "bot", "type_" + k, TYPE_LABEL.get(k, k))


def feature_label(lang: str, k: str) -> str:
    return text_or(lang, "bot", "feat_" + k, FEATURE_LABEL.get(k, k))


def btn(label: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=label, callback_data=data)


def mark(active: bool, label: str) -> str:
    return f"• {label}" if active else label


def to_int(v, default=None):
    try:
        return int(str(v).strip().lstrip("#"))
    except (TypeError, ValueError):
        return default


async def campaign_for_bot(cid: int, sess: dict | None):
    seen: set[int] = set()
    while cid and cid not in seen:
        seen.add(cid)
        c = await STATE.repo.get_campaign(cid)
        if not c:
            return None
        if c["merged_into"]:
            cid = c["merged_into"]
            continue
        scope = scope_of(sess)
        if scope is not None and not set(loads(c["brands"], [])) & set(scope):
            return None
        return c
    return None


def denied_markup(lang: str) -> InlineKeyboardMarkup:
    rows = main_menu_kb(lang).inline_keyboard
    rows.append([btn(t(lang, "shell", "login"), "m:login")])
    return ikb(rows)


def menu_text(lang: str) -> str:
    return f"<b>Fraud Radar</b>\n{esc(t(lang, 'bot', 'menu_hint'))}"


def check_text(lang: str) -> str:
    return (f"<b>{esc(t(lang, 'shell', 'check_title'))}</b>\n{esc(t(lang, 'bot', 'check_screen'))}\n\n"
            f"{esc(t(lang, 'shell', 'privacy'))}")


def profile_summary(lang: str, r) -> str:
    if not r:
        return t(lang, "bot", "more_profile_off")
    bits = []
    if r["age_group"]:
        bits.append(t(lang, "age", r["age_group"]))
    if r["gender"]:
        bits.append(t(lang, "gender", r["gender"]))
    if r["region"]:
        bits.append(t(lang, "region", r["region"]))
    return " · ".join(bits) if bits else t(lang, "bot", "more_profile_off")


def age_kb(lang: str) -> InlineKeyboardMarkup:
    return kb([[(t(lang, "age", a), f"age:{a}") for a in AGE_GROUPS[:3]],
               [(t(lang, "age", a), f"age:{a}") for a in AGE_GROUPS[3:]],
               [(t(lang, "ui", "skip"), "age:skip")]])


async def more_view(uid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    rid = reporter_id(uid)
    sub = await STATE.repo.val("SELECT 1 FROM subscriber WHERE reporter_id=?", (rid,), 0)
    reporter = await STATE.repo.get_reporter(rid)
    lang_label = "Русский" if lang == "ru" else "O'zbekcha"
    lines = [f"<b>{esc(t(lang, 'shell', 'nav_more'))}</b>",
             f"{esc(t(lang, 'bot', 'more_lang'))}: {esc(lang_label)}",
             f"{esc(t(lang, 'bot', 'more_sub'))}: {esc(t(lang, 'bot', 'more_sub_on' if sub else 'more_sub_off'))}",
             f"{esc(t(lang, 'bot', 'more_profile'))}: {esc(profile_summary(lang, reporter))}"]
    if sess:
        lines.append(f"{esc(t(lang, 'bot', 'more_analyst'))}: {esc(sess['u'])} · {esc(sess.get('org_name') or '')}")
    else:
        lines.append(f"{esc(t(lang, 'bot', 'more_analyst'))}: {esc(t(lang, 'bot', 'more_analyst_off'))}")
    rows = [[btn(mark(lang == "uz", "O'zbekcha"), "lang:uz"), btn(mark(lang == "ru", "Русский"), "lang:ru")]]
    rows.append([btn(t(lang, "bot", "btn_unsub"), "m:unsub") if sub else btn(t(lang, "bot", "btn_sub"), "m:sub")])
    rows.append([btn(t(lang, "bot", "btn_profile"), "m:profile")])
    if sess:
        rows.append([btn(t(lang, "bot", "btn_campaigns"), "m:camp"), btn(t(lang, "bot", "btn_queue"), "m:queue")])
        rows.append([btn(t(lang, "bot", "btn_regions"), "m:reg"), btn(t(lang, "bot", "btn_metrics"), "m:met")])
        rows.append([btn(t(lang, "bot", "btn_log"), "m:log")])
        rows.append([btn(f"{t(lang, 'shell', 'logout')} · {sess['u']}", "a:logout")])
    else:
        rows.append([btn(t(lang, "shell", "login"), "m:login")])
    rows.append([btn(t(lang, "bot", "btn_csv"), "m:csv")])
    rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_csv_site"),
                                      url=f"{settings.base_url}/opendata/aggregates.csv")])
    if settings.domain:
        rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_site"),
                                          web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))])
    rows.append([btn(t(lang, "bot", "btn_help"), "m:help"), btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(rows)


async def schemes_view(lang: str, q: str = "") -> tuple[str, InlineKeyboardMarkup]:
    rows_data = await STATE.repo.list_schemes(q=q or None, only_published=True)
    lines = [f"<b>{esc(t(lang, 'bot', 'schemes_title'))}</b>",
             esc(t(lang, "bot", "schemes_subtitle"))]
    if q:
        lines.append(esc(t(lang, "bot", "filter_q", q=q)))
    if not rows_data:
        lines.append(f"\n{esc(t(lang, 'bot', 'schemes_empty'))}")
    mk: list[list[InlineKeyboardButton]] = []
    for r in rows_data:
        lines.append(f"\n<b>{r['id']}. {esc(r['title'])}</b>\n{esc(r['summary'])}")
        mk.append([btn(clip(f"{r['id']}. {r['title']}", 55), f"s:v:{r['id']}")])
    nav_row = [btn(t(lang, "bot", "btn_search"), "s:q")]
    if q:
        nav_row.append(btn(t(lang, "bot", "btn_reset"), "s:reset"))
    mk.append(nav_row)
    mk.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


async def scheme_detail_view(sid: int | str, lang: str) -> tuple[str, InlineKeyboardMarkup]:
    r = await STATE.repo.get_scheme(sid)
    if not r or not r["published"]:
        return t(lang, "bot", "schemes_empty"), kb([[(t(lang, "bot", "btn_list"), "m:schemes"),
                                                     (t(lang, "bot", "btn_menu"), "m:home")]])
    signs = loads(r["signs_json"], [])
    advice = loads(r["advice_json"], [])
    lines = [
        f"<b>{esc(r['title'])}</b> (Категория {r['id']})",
        f"\n<b>{esc(t(lang, 'bot', 'scheme_how'))}</b>\n{esc(r['description'])}",
    ]
    if signs:
        lines.append(f"\n<b>{esc(t(lang, 'bot', 'scheme_signs'))}</b>")
        for item in signs:
            lines.append(f"- {esc(item)}")
    if advice:
        lines.append(f"\n<b>{esc(t(lang, 'bot', 'scheme_advice'))}</b>")
        for item in advice:
            lines.append(f"- {esc(item)}")
    mk = kb([
        [(t(lang, "bot", "scheme_check_cta"), "m:check")],
        [(t(lang, "bot", "btn_list"), "m:schemes"), (t(lang, "bot", "btn_menu"), "m:home")],
    ])
    return "\n".join(lines), mk


def aggregates_csv(rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["scheme", "region", "week", "age_group", "gender", "reports"])
    for r in rows:
        if (r["n"] or 0) >= 10:  # same rule as /opendata/aggregates.csv: small cells are never published
            w.writerow([r["scheme"], r["region"] or "", r["week"], r["age_group"] or "", r["gender"] or "", r["n"]])
    return buf.getvalue()


async def campaigns_view(uid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    st = camp_state(uid)
    analyst = bool(sess)
    status = st.get("status") if st.get("status") in ("live", "quiet", "all") else "live"
    st["status"] = status
    rows_data = await STATE.repo.list_campaigns(
        (st.get("scheme") or None) if analyst else None,
        None if status == "all" else status,
        (st.get("verdict") or None) if analyst else None,
        (st.get("source") or None) if analyst else None,
        (st.get("sort") or "last") if analyst else "last",
        (st.get("q") or None) if analyst else None,
        300,
        scope_of(sess),
    )
    pages = max(1, math.ceil(len(rows_data) / PAGE))
    page = min(max(0, int(st.get("page", 0) or 0)), pages - 1)
    st["page"] = page
    page_rows = rows_data[page * PAGE:(page + 1) * PAGE]
    lines = [f"<b>{esc(t(lang, 'shell', 'nav_campaigns'))}</b>"]
    if pages > 1:
        lines.append(esc(t(lang, "bot", "page", page=page + 1, pages=pages)))
    if analyst and st.get("q"):
        lines.append(esc(t(lang, "bot", "filter_q", q=st["q"])))
    if not page_rows:
        lines.append(esc(t(lang, "shell", "campaigns_empty")))
    for c in page_rows:
        scheme_name = t(lang, "scheme", c["scheme"] or "other")
        bits = [f"#{c['id']}"] if analyst else []
        bits.append(status_label(lang, c["status"]))
        bits.append(f"{nf(c['signal_count'])} {t(lang, 'shell', 'msgs')}")
        bits.append(f"{t(lang, 'shell', 'last_seen')}: {ago(c['last_signal_at'], lang)}")
        if c["growth_24h"]:
            bits.append(t(lang, "shell", "per_day", n=c["growth_24h"]))
        br = loads(c["brands"], [])
        if br:
            bits.append(", ".join(brand_name(b) for b in br[:2]))
        if analyst:
            bits.append(verdict_label(lang, c["verdict"]))
        line = f"• <b>{esc(scheme_name)}</b> - {esc(' · '.join(bits))}"
        badges = source_badges(lang, c)
        if badges:
            line += f"\n  {esc(' · '.join(badges))}"
        lines.append(line)
    mk: list[list[InlineKeyboardButton]] = []
    for c in page_rows:
        scheme_name = t(lang, "scheme", c["scheme"] or "other")
        label = f"#{c['id']} {scheme_name}" if analyst else scheme_name
        mk.append([btn(clip(label, 55), f"c:v:{c['id']}")])
    mk.append([btn(mark(status == "live", t(lang, "shell", "f_live")), "c:st:live"),
               btn(mark(status == "quiet", t(lang, "shell", "f_quiet")), "c:st:quiet"),
               btn(mark(status == "all", t(lang, "shell", "f_all")), "c:st:all")])
    if analyst:
        mk.append([btn(t(lang, "bot", "btn_search"), "c:q"), btn(t(lang, "bot", "btn_filters"), "c:flt"),
                   btn(t(lang, "bot", "btn_reset"), "c:reset")])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(btn(t(lang, "bot", "btn_prev"), f"c:pg:{page - 1}"))
        if page < pages - 1:
            nav.append(btn(t(lang, "bot", "btn_next"), f"c:pg:{page + 1}"))
        if nav:
            mk.append(nav)
    mk.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


def filters_view(uid: int, lang: str) -> tuple[str, InlineKeyboardMarkup]:
    st = camp_state(uid)
    rows: list[list[InlineKeyboardButton]] = []
    rows.append([btn(mark(not st.get("scheme"), t(lang, "bot", "all_schemes")), "c:set:scheme:all")])
    schemes = list(FRAUD_SCHEMES)
    for i in range(0, len(schemes), 2):
        rows.append([btn(mark(st.get("scheme") == s, t(lang, "scheme", s)), f"c:set:scheme:{s}")
                     for s in schemes[i:i + 2]])
    rows.append([btn(mark(not st.get("source"), t(lang, "bot", "all_sources")), "c:set:source:all")])
    srcs = ["citizen", "channel", "dataset", "synthetic"]
    for i in range(0, len(srcs), 2):
        rows.append([btn(mark(st.get("source") == s, source_label(lang, s)), f"c:set:source:{s}")
                     for s in srcs[i:i + 2]])
    rows.append([btn(mark(not st.get("verdict"), t(lang, "bot", "any_verdict")), "c:set:verdict:all")])
    for i in range(0, len(VERDICT_CODES), 2):
        rows.append([btn(mark(st.get("verdict") == v, verdict_label(lang, v)), f"c:set:verdict:{v}")
                     for v in VERDICT_CODES[i:i + 2]])
    sorts = [("last", "sort_last"), ("growth", "sort_growth"), ("signals", "sort_signals"), ("first", "sort_first")]
    for i in range(0, len(sorts), 2):
        rows.append([btn(mark((st.get("sort") or "last") == code, t(lang, "bot", key)), f"c:set:sort:{code}")
                     for code, key in sorts[i:i + 2]])
    rows.append([btn(t(lang, "bot", "btn_list"), "m:camp"), btn(t(lang, "bot", "btn_reset"), "c:reset")])
    rows.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
    lines = [f"<b>{esc(t(lang, 'bot', 'filters_title'))}</b>"]
    if st.get("q"):
        lines.append(esc(t(lang, "bot", "filter_q", q=st["q"])))
    return "\n".join(lines), ikb(rows)


_URL_RX = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_DOMAIN_RX = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+(?:[a-z]{2,}|xn--[a-z0-9-]+)(?:/\S*)?")
_HANDLE_RX = re.compile(r"(?i)@[a-z0-9_]{3,}")


def public_example(text: str) -> str:
    """Public campaign example: numbers are masked by sanitize, links/domains/handles are not shown either."""
    s = sanitize(text or "", 280)
    s = _URL_RX.sub("***", s)
    s = _DOMAIN_RX.sub("***", s)
    s = _HANDLE_RX.sub("***", s)
    return s


async def campaign_card_view(cid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c = await campaign_for_bot(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), kb([[(t(lang, "bot", "back_campaigns"), "m:camp"),
                                                         (t(lang, "bot", "btn_menu"), "m:home")]])
    cid = c["id"]
    scheme_code = c["scheme"] or "other"
    scheme_name = t(lang, "scheme", scheme_code)
    tags = [status_label(lang, c["status"])]
    if sess:
        tags += [f"#{cid}", verdict_label(lang, c["verdict"])]
    badges = source_badges(lang, c)
    lines = [f"<b>{esc(scheme_name)}</b>", esc(" · ".join(tags + badges))]
    stats = [f"{nf(c['signal_count'])} {t(lang, 'shell', 'col_msgs')}",
             t(lang, "shell", "per_day", n=c["growth_24h"] or 0),
             f"{t(lang, 'shell', 'started')}: {dt(c['first_signal_at'], '%d.%m.%Y')}"]
    if sess:
        people = STATE.engine.citizen_reporters(STATE.engine.cstats.get(cid, {}).get("root"))
        stats.append(f"{t(lang, 'bot', 'citizens')}: {people}")
        stats.append(f"{t(lang, 'bot', 'share_c')}: {pct(c['share_c'])}")
    else:
        people = 0
    lines.append(esc(" · ".join(stats)))
    br = loads(c["brands"], [])
    daily = await STATE.repo.campaign_daily(cid)
    if not sess:
        lines.append(f"\n<b>{esc(t(lang, 'ui', 'todo_label'))}</b>\n{esc(t(lang, 'advice', scheme_code))}")
        sigs = await STATE.repo.campaign_signals(cid, 12)
        example = next((public_example(s["text_masked"] or "") for s in sigs if s["text_masked"]), None)
        if example:
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'example'))}</b>\n{esc(example)}")
        if br:
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'on_behalf'))}</b>: {esc(', '.join(brand_name(b) for b in br))}")
        if len(daily) > 1:
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'by_day'))}</b>")
            for d in daily:
                lines.append(esc(t(lang, "bot", "daily_row", d=d["d"], n=d["n"], c=d["c"] or 0)))
        mk: list[list[InlineKeyboardButton]] = []
        if len(daily) > 1:
            mk.append([btn(t(lang, "bot", "btn_daily"), f"c:day:{cid}")])
        mk.append([btn(t(lang, "bot", "back_campaigns"), "m:camp"), btn(t(lang, "bot", "btn_menu"), "m:home")])
        return "\n".join(lines), ikb(mk)
    warning = await STATE.repo.last_warning(cid)
    decide = STATE.warnings.decide(STATE.engine.cstats.get(cid, dict(c)))
    need_share = settings.c("warning", "auto_share_c", 0.70)
    need_rep = int(settings.c("warning", "auto_reporters", 10))
    lines.append(f"\n{esc(t(lang, 'bot', 'warning_title'))}: "
                 f"{esc(warn_state(lang, warning['state']) if warning else '-')}")
    lines.append(esc(t(lang, "bot", "warn_decide", v=t(lang, "ui", "yes" if decide == "auto" else "no"))))
    lines.append(f"  {'✓' if c['malicious'] else '✗'} {esc(t(lang, 'bot', 'rule_malicious'))}")
    lines.append(f"  {'✓' if (c['share_c'] or 0) >= need_share else '✗'} "
                 f"{esc(t(lang, 'bot', 'rule_share', share=pct(c['share_c']), need=pct(need_share)))}")
    lines.append(f"  {'✓' if people >= need_rep else '✗'} "
                 f"{esc(t(lang, 'bot', 'rule_reporters', people=people, need=need_rep))}")
    mk = [[btn(t(lang, "bot", "btn_daily"), f"c:day:{cid}"),
           btn(t(lang, "bot", "btn_signals"), f"c:sig:{cid}:0")],
          [btn(t(lang, "bot", "btn_indicators"), f"c:ind:{cid}:0"),
           btn(t(lang, "bot", "btn_graph"), f"c:gr:{cid}")],
          [btn(t(lang, "bot", "btn_demo"), f"c:demo:{cid}"),
           btn(t(lang, "bot", "btn_contrib"), f"c:con:{cid}")],
          [btn(t(lang, "bot", "btn_export_csv"), f"a:ex:csv:{cid}"),
           btn(t(lang, "bot", "btn_json"), f"a:ex:json:{cid}")],
          [btn(t(lang, "bot", "btn_uncheck") if v == "unchecked" else mark(c["verdict"] == v, verdict_label(lang, v)),
               f"a:verdict:{cid}:{v}") for v in VERDICT_CODES]]
    if warning and warning["state"] == "queued":
        mk.append([btn(t(lang, "bot", "warning_open_queue"), "m:queue")])
    elif c["verdict"] != "false":
        mk.append([btn(t(lang, "bot", "warning_prepare"), f"a:warn:{cid}")])
    mk.append([btn(t(lang, "bot", "btn_merge"), f"a:merge:{cid}")])
    mk.append([btn(t(lang, "bot", "back_campaigns"), "m:camp"), btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


async def indicators_view(cid: int, page: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c = await campaign_for_bot(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
    cid = c["id"]
    inds = [i for i in await STATE.repo.campaign_indicators(cid) if i["type"] != "brand"]
    pages = max(1, math.ceil(len(inds) / IND_PAGE))
    page = min(max(0, page), pages - 1)
    lines = [f"<b>{esc(t(lang, 'bot', 'ind_title'))}</b> · #{cid} · {len(inds)}"]
    if pages > 1:
        lines.append(esc(t(lang, "bot", "page", page=page + 1, pages=pages)))
    slice_inds = inds[page * IND_PAGE:(page + 1) * IND_PAGE]
    if not slice_inds:
        lines.append(esc(t(lang, "bot", "no_indicators")))
    for i in slice_inds:
        row = f"{esc(type_label(lang, i['type']))}: <code>{esc(i['value'])}</code> · {i['n']}"
        if i["in_feed"]:
            row += f" · {esc(t(lang, 'bot', 'ind_feed'))}"
        lines.append(row)
    mk: list[list[InlineKeyboardButton]] = []
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(btn(t(lang, "bot", "btn_prev"), f"c:ind:{cid}:{page - 1}"))
        if page < pages - 1:
            nav.append(btn(t(lang, "bot", "btn_next"), f"c:ind:{cid}:{page + 1}"))
        if nav:
            mk.append(nav)
    mk.append([btn(t(lang, "bot", "btn_export_csv"), f"a:ex:csv:{cid}"),
               btn(t(lang, "bot", "btn_json"), f"a:ex:json:{cid}")])
    mk.append([btn(t(lang, "bot", "back_campaign"), f"c:v:{cid}"), btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


async def signals_view(cid: int, page: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c = await campaign_for_bot(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
    cid = c["id"]
    sigs = await STATE.repo.campaign_signals(cid, 60)
    pages = max(1, math.ceil(len(sigs) / SIG_PAGE))
    page = min(max(0, page), pages - 1)
    lines = [f"<b>{esc(t(lang, 'bot', 'sig_title'))}</b> · #{cid} · {len(sigs)}"]
    if pages > 1:
        lines.append(esc(t(lang, "bot", "page", page=page + 1, pages=pages)))
    slice_sigs = sigs[page * SIG_PAGE:(page + 1) * SIG_PAGE]
    if not slice_sigs:
        lines.append(esc(t(lang, "bot", "sig_empty")))
    for s in slice_sigs:
        txt = clip(" ".join((s["text_masked"] or t(lang, "bot", "no_text")).split()), 400)  # channel posts run to pages
        meta = f"{source_label(lang, s['source'])} · {dt(s['ts'], '%d.%m %H:%M')} · #{s['id']}"
        lines.append(f"{EMOJI.get(s['level'], '')} <b>{esc(s['level'])}</b> · {esc(txt)}\n  {esc(meta)}")
    mk: list[list[InlineKeyboardButton]] = []
    for s in slice_sigs:
        mk.append([btn(f"{t(lang, 'bot', 'btn_split')} #{s['id']}", f"a:split:{s['id']}:{cid}")])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(btn(t(lang, "bot", "btn_prev"), f"c:sig:{cid}:{page - 1}"))
        if page < pages - 1:
            nav.append(btn(t(lang, "bot", "btn_next"), f"c:sig:{cid}:{page + 1}"))
        if nav:
            mk.append(nav)
    mk.append([btn(t(lang, "bot", "back_campaign"), f"c:v:{cid}"), btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


async def daily_view(cid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c = await campaign_for_bot(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
    cid = c["id"]
    daily = await STATE.repo.campaign_daily(cid)
    lines = [f"<b>{esc(t(lang, 'bot', 'daily_title'))}</b> · #{cid}"]
    if not daily:
        lines.append(esc(t(lang, "bot", "daily_empty")))
    if len(daily) > DAILY_ROWS:  # a long campaign has hundreds of days: the latest ones fit one message
        lines.append(esc(t(lang, "bot", "daily_more", n=DAILY_ROWS, total=len(daily))))
        daily = daily[-DAILY_ROWS:]
    for d in daily:
        lines.append(esc(t(lang, "bot", "daily_row", d=d["d"], n=d["n"], c=d["c"] or 0)))
    markup = kb([[(t(lang, "bot", "back_campaign"), f"c:v:{cid}"), (t(lang, "bot", "btn_menu"), "m:home")]])
    return "\n".join(lines), markup


async def demo_view(cid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c = await campaign_for_bot(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
    cid = c["id"]
    demo = await STATE.repo.campaign_demography(cid)
    lines = [f"<b>{esc(t(lang, 'bot', 'demo_title'))}</b>" + (f" · {demo['reporters']}" if demo["reporters"] else "")]
    if not demo["reporters"]:
        lines.append(esc(t(lang, "bot", "demo_empty")))
    for title_key, key, section in (("demo_age", "age", "age"), ("demo_gender", "gender", "gender"),
                                    ("demo_region", "region", "region")):
        cnt = demo.get(key)
        if not cnt:
            continue
        lines.append(f"\n<b>{esc(t(lang, 'bot', title_key))}</b>")
        for k, v in cnt.most_common(6):
            lines.append(f"{esc(t(lang, section, k))}: {v}")
    markup = kb([[(t(lang, "bot", "back_campaign"), f"c:v:{cid}"), (t(lang, "bot", "btn_menu"), "m:home")]])
    return "\n".join(lines), markup


async def contrib_view(cid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c = await campaign_for_bot(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
    cid = c["id"]
    contrib = await STATE.repo.campaign_contributions(cid)
    top = sorted(((k, v) for k, v in contrib.items() if v > 0), key=lambda kv: kv[1], reverse=True)[:6]
    lines = [f"<b>{esc(t(lang, 'bot', 'contrib_title'))}</b>"]
    if not top:
        lines.append(esc(t(lang, "bot", "contrib_empty")))
    for k, v in top:
        lines.append(f"{esc(feature_label(lang, k))}: {v:.2f}")
    markup = kb([[(t(lang, "bot", "back_campaign"), f"c:v:{cid}"), (t(lang, "bot", "btn_menu"), "m:home")]])
    return "\n".join(lines), markup


async def graph_payload(cid: int, sess: dict | None):
    c = await campaign_for_bot(cid, sess)
    if not c:
        return None, None, None, None
    cid = c["id"]
    sigs, edges = await STATE.repo.graph(cid)
    nodes = [{"data": {"id": f"s{s['id']}", "label": f"#{s['id']}", "kind": "signal",
                       "level": s["level"], "source": s["source"]}} for s in sigs]
    seen: set[str] = set()
    links = []
    for e in edges:
        iid = f"i{e['iid']}"
        if iid not in seen:
            seen.add(iid)
            val = str(e["value"])
            if len(val) > 28:
                val = val[:26] + "…"
            nodes.append({"data": {"id": iid, "label": val, "kind": e["type"]}})
        links.append({"data": {"id": f"e{e['signal_id']}_{e['iid']}",
                               "source": f"s{e['signal_id']}", "target": iid}})
    return c, sigs, edges, {"elements": nodes + links}


async def graph_view(cid: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    c, sigs, edges, _ = await graph_payload(cid, sess)
    if not c:
        return t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
    cid = c["id"]
    lines = [f"<b>{esc(t(lang, 'bot', 'graph_title'))}</b> · #{cid}"]
    if not sigs and not edges:
        lines.append(esc(t(lang, "bot", "graph_empty")))
    else:
        shown = sigs[:20]
        if len(sigs) > len(shown):
            lines.append(esc(t(lang, "bot", "graph_more", n=len(shown))))
        if shown:
            lines.append(f"\n<b>{esc(t(lang, 'bot', 'sig_title'))}</b>")
            for s in shown:
                lines.append(esc(t(lang, "bot", "graph_sig", id=s["id"], level=s["level"],
                                    source=source_label(lang, s["source"]))))
        inds: dict[str, tuple[str, str, list[int]]] = {}
        for e in edges:
            iid = f"i{e['iid']}"
            if iid not in inds:
                inds[iid] = (e["type"], str(e["value"]), [])
            if e["signal_id"] not in inds[iid][2]:
                inds[iid][2].append(e["signal_id"])
        if inds:
            lines.append(f"\n<b>{esc(t(lang, 'bot', 'ind_title'))}</b>")
            top = sorted(inds.values(), key=lambda x: -len(x[2]))
            if len(top) > GRAPH_INDS:
                lines.append(esc(t(lang, "bot", "graph_ind_more", n=GRAPH_INDS, total=len(top))))
                top = top[:GRAPH_INDS]
            for typ, val, sig_ids in top:
                refs = " ".join(f"#{sid}" for sid in sig_ids[:8])
                if len(sig_ids) > 8:
                    refs += " …"
                lines.append(esc(t(lang, "bot", "graph_ind", type=type_label(lang, typ), value=clip(val, 60), signals=refs)))
    markup = kb([[(t(lang, "bot", "graph_json"), f"a:ex:graph:{cid}")],
                 [(t(lang, "bot", "back_campaign"), f"c:v:{cid}"), (t(lang, "bot", "btn_menu"), "m:home")]])
    return "\n".join(lines), markup


def _csv(path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(line for line in fh if not line.startswith("#"))]


def _csv_notes(path) -> list[str]:
    if not path.is_file():
        return []
    return [line[1:].strip() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#")]


async def regions_view(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    od = DATA / "opendata"
    base = []
    for r in _csv(od / "regions_baseline.csv"):
        v = list(r.values())
        try:
            base.append({"region": r["region"], "total": int(v[1]), "fraud": int(v[2]),
                         "online": int(v[3]), "share": int(v[4])})
        except (KeyError, IndexError, ValueError):
            continue
    siat = _csv(od / "siat_901.csv")
    sig_map = {r["region"]: {"n": r["n"], "reporters": r["reporters"]} for r in await STATE.repo.region_signals()}
    lines = [f"<b>{esc(t(lang, 'shell', 'nav_regions'))}</b>"]
    lines.append(f"\n<b>{esc(t(lang, 'shell', 'reg_citizens'))}</b>")
    if sig_map:
        for code, v in sorted(sig_map.items(), key=lambda kv: kv[1]["n"], reverse=True):
            lines.append(f"{esc(t(lang, 'region', code))}: {v['n']} · {esc(t(lang, 'bot', 'citizens'))}: {v['reporters']}")
    else:
        lines.append(esc(t(lang, "shell", "reg_no_data")))
    if siat:
        try:
            last = siat[-1]
            prev = siat[-2] if len(siat) > 1 else None
            head = f"{nf(int(last['frauds']))} · {esc(last['year'])}"
            if prev and int(prev["frauds"]):
                growth = round((int(last["frauds"]) / int(prev["frauds"]) - 1) * 100)
                head += f" · {esc(t(lang, 'shell', 'reg_growth', p=growth, y=prev['year']))}"
        except (KeyError, ValueError, ZeroDivisionError):
            head = ""
        if head:
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'reg_country'))}</b>\n{head}")
        lines.append(f"{esc(t(lang, 'shell', 'reg_source'))}: SIAT 901 · stat.uz")
    if base:
        lines.append(f"\n<b>{esc(t(lang, 'shell', 'reg_mvd'))}</b> · {esc(t(lang, 'shell', 'reg_mvd_note'))}")
        lines.append(f"{esc(t(lang, 'shell', 'reg_source'))}: data.egov.uz · 1-008-0031")
        for r in base:
            lines.append(f"{esc(t(lang, 'region', r['region']))}: {r['fraud']} · "
                         f"{esc(t(lang, 'shell', 'col_online'))} {r['online']} · "
                         f"{esc(t(lang, 'shell', 'col_share'))} {r['share']}%")
    markup = ikb([[InlineKeyboardButton(text=t(lang, "bot", "btn_csv"),
                                        url=f"{settings.base_url}/opendata/aggregates.csv")],
                  [btn(t(lang, "bot", "btn_menu"), "m:home")]])
    return "\n".join(lines), markup


def _fmt(v, digits: int = 2) -> str:
    return f"{float(v):.{digits}f}" if isinstance(v, (int, float)) else "-"


async def metrics_view(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    p = ARTIFACTS / "metrics.json"
    m = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    counts = await STATE.repo.counts()
    singles = max(0, counts["eligible"] - counts["in_campaigns"])
    live = {"n": counts["in_campaigns"], "k": counts["campaigns"],
            "ratio": round(counts["in_campaigns"] / counts["campaigns"], 1) if counts["campaigns"] else None,
            "eligible": counts["eligible"], "objects": counts["campaigns"] + singles,
            "ratio_all": round(counts["eligible"] / (counts["campaigns"] + singles), 2)
            if (counts["campaigns"] + singles) else None}
    speed = await STATE.repo.q("SELECT created_at_signal s, created_after_hours h FROM campaign "
                               "WHERE merged_into IS NULL AND created_at_signal IS NOT NULL")
    sp = sorted(r["h"] for r in speed if r["h"] is not None)
    live["median_hours"] = sp[len(sp) // 2] if sp else None
    live["median_signal"] = sorted(r["s"] for r in speed)[len(speed) // 2] if speed else None
    lines = [f"<b>{esc(t(lang, 'shell', 'nav_metrics'))}</b>",
             esc(t(lang, "bot", "met_live", n=nf(live["n"]), k=nf(live["k"]))),
             f"{esc(t(lang, 'shell', 'met_per_campaign'))}: {live['ratio'] if live['ratio'] is not None else '-'}",
             f"{esc(t(lang, 'bot', 'met_ratio_all'))}: {live['ratio_all'] if live['ratio_all'] is not None else '-'}",
             f"{esc(t(lang, 'bot', 'met_median_hours'))}: "
             f"{_fmt(live['median_hours'], 1) if live['median_hours'] is not None else '-'}",
             f"{esc(t(lang, 'bot', 'met_median_signal'))}: "
             f"{live['median_signal'] if live['median_signal'] is not None else '-'}",
             f"{esc(t(lang, 'shell', 'met_signals'))}: {nf(counts['signals'])}"]
    if m:
        risk = m.get("risk") or {}
        sc = m.get("scheme") or {}
        data = m.get("data") or {}
        if risk:
            if risk.get("precision_C") is not None:
                lines.append(f"{esc(t(lang, 'shell', 'met_precision'))}: {pct(risk['precision_C'])}")
            lines.append(f"{esc(t(lang, 'bot', 'met_auc'))}: {_fmt(risk.get('auc'))}")
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_risk'))}</b>")
            for lv in ("A", "B", "C"):
                row = (risk.get("levels") or {}).get(lv)
                if row:
                    pv = pct((row.get("fraud") or 0) / row["n"]) if row.get("n") else pct(0)
                    lines.append(esc(t(lang, "bot", "met_level_row", level=f"{EMOJI[lv]} {lv}",
                                        n=row.get("n", 0), p=pv)))
            if risk.get("by_lang"):
                lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_by_lang'))}</b>")
                for lg, row in risk["by_lang"].items():
                    pc = pct(row["precision_C"]) if row.get("precision_C") is not None else "-"
                    pa = pct(row["fraud_in_A"]) if row.get("fraud_in_A") is not None else "-"
                    lines.append(esc(t(lang, "bot", "met_by_lang_row", name=lang_name(lang, lg),
                                        n=row.get("n", 0), pc=pc, pa=pa, auc=_fmt(row.get("auc")))))
        if sc:
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_scheme'))}</b> · macro-F1 {_fmt(sc.get('macro_f1'))}")
            for cls, row in (sc.get("per_class") or {}).items():
                lines.append(esc(t(lang, "bot", "met_scheme_row", scheme=t(lang, "scheme", cls or "other"),
                                    f1=_fmt(row.get("f1")), p=_fmt(row.get("precision")),
                                    r=_fmt(row.get("recall")), n=row.get("support", 0))))
            if sc.get("by_lang"):
                lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_by_lang'))}</b>")
                for lg, row in sc["by_lang"].items():
                    lines.append(esc(t(lang, "bot", "met_scheme_lang_row", name=lang_name(lang, lg),
                                        f1=_fmt(row.get("macro_f1")))))
        if data:
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_data'))}</b>")
            lines.append(esc(t(lang, "bot", "met_data_total", total=nf(data.get("total", 0)),
                                train=nf(data.get("train", 0)), test=nf(data.get("test", 0)))))
            for src, n in sorted((data.get("by_source") or {}).items(), key=lambda kv: kv[1], reverse=True):
                lines.append(esc(t(lang, "bot", "met_source_row",
                                    source=source_label(lang, src) if src in SOURCE_CODES else src, n=n)))
        if m.get("labeling_note"):
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_labeling'))}</b>\n{esc(m['labeling_note'])}")
        if m.get("notes"):
            lines.append(f"\n<b>{esc(t(lang, 'shell', 'met_limits'))}</b>")
            for note in m["notes"]:
                lines.append(f"- {esc(note)}")
        if m.get("generated_at"):
            lines.append(f"\n{esc(t(lang, 'bot', 'met_generated', date=dt(m['generated_at'], '%d.%m.%Y %H:%M')))}")
    else:
        lines.append(f"\n{esc(t(lang, 'bot', 'metrics_no_ml'))}")
    markup = kb([[(t(lang, "bot", "btn_more"), "m:more"), (t(lang, "bot", "btn_menu"), "m:home")]])
    return "\n".join(lines), markup


async def log_view(page: int, lang: str, sess: dict | None) -> tuple[str, InlineKeyboardMarkup]:
    rows_all = await STATE.repo.action_log_rows(sess.get("org") if scope_of(sess) is not None else None)
    pages = max(1, math.ceil(len(rows_all) / LOG_PAGE))
    page = min(max(0, page), pages - 1)
    lines = [f"<b>{esc(t(lang, 'bot', 'btn_log'))}</b>"]
    if pages > 1:
        lines.append(esc(t(lang, "bot", "page", page=page + 1, pages=pages)))
    rows = rows_all[page * LOG_PAGE:(page + 1) * LOG_PAGE]
    if not rows:
        lines.append(esc(t(lang, "bot", "log_empty")))
    for r in rows:
        p = loads(r["payload"], {})
        act_key = "act_" + (r["action"] or "")
        act = t(lang, "bot", act_key)
        if act == act_key:
            act = r["action"] or "-"
        line = f"{dt(r['ts'], '%d.%m %H:%M')} · <b>{esc(act)}</b>"
        if r["object_type"] == "campaign" and r["object_id"]:
            line += f" · #{r['object_id']}"
        elif r["object_id"]:
            line += f" · #{r['object_id']}"
        if r["actor"]:
            line += f" · {esc(r['actor'])}"
        if isinstance(p, dict) and p:
            bits = []
            for k, v in p.items():
                pk_key = "pl_" + str(k)
                pk = t(lang, "bot", pk_key)
                if pk == pk_key:
                    pk = k
                bits.append(f"{esc(pk)}: {esc(v)}")
            line += "\n  " + " · ".join(bits)
        lines.append(line)
    mk: list[list[InlineKeyboardButton]] = []
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(btn(t(lang, "bot", "btn_prev"), f"l:pg:{page - 1}"))
        if page < pages - 1:
            nav.append(btn(t(lang, "bot", "btn_next"), f"l:pg:{page + 1}"))
        if nav:
            mk.append(nav)
    mk.append([btn(t(lang, "bot", "btn_more"), "m:more"), btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


# ---------------- warnings queue in the bot
async def warning_accessible(wid: int, sess: dict | None):
    w = await STATE.repo.get_warning(wid)
    if not w:
        return None, None
    c = await campaign_for_bot(w["campaign_id"], sess)
    if not c:
        return None, None
    return w, c


async def queue_view(lang: str, sess: dict) -> tuple[str, InlineKeyboardMarkup]:
    queued = [w for w in await STATE.repo.warnings_list(("queued",))
              if await campaign_for_bot(w["campaign_id"], sess)]
    done = [w for w in await STATE.repo.warnings_list(("sent", "recalled", "rejected"))
            if await campaign_for_bot(w["campaign_id"], sess)]
    subs = await STATE.repo.val("SELECT COUNT(*) FROM subscriber", (), 0)
    lines = [f"<b>{esc(t(lang, 'bot', 'btn_queue'))}</b>",
             esc(t(lang, "bot", "queue_subs", n=subs)),
             esc(t(lang, "bot", "queue_rule", share=pct(settings.c("warning", "auto_share_c", 0.70)),
                   reporters=settings.c("warning", "auto_reporters", 10)))]
    if not queued:
        lines.append(esc(t(lang, "bot", "queue_empty")))
    for w in queued:
        scheme_name = t(lang, "scheme", w["scheme"] or "other")
        extra = f" · {t(lang, 'bot', 'warn_mode_auto')}" if w["mode"] == "auto" else ""
        lines.append(f"• #{w['id']} <b>{esc(scheme_name)}</b> · "
                     f"{esc(t(lang, 'bot', 'warn_campaign', cid=w['campaign_id']))} · "
                     f"{nf(w['signal_count'] or 0)} {esc(t(lang, 'shell', 'msgs'))} · "
                     f"{esc(ago(w['created_at'], lang))}{esc(extra)}")
    mk: list[list[InlineKeyboardButton]] = []
    for w in queued:
        scheme_name = t(lang, "scheme", w["scheme"] or "other")
        mk.append([btn(clip(f"#{w['id']} {scheme_name}", 55), f"q:w:{w['id']}")])
    mk.append([btn(f"{t(lang, 'bot', 'queue_history')} ({len(done)})", "q:hist:0")])
    mk.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


async def warning_detail_view(wid: int, lang: str, sess: dict, prefix: str | None = None):
    w, c = await warning_accessible(wid, sess)
    if not w:
        return t(lang, "bot", "warn_not_found"), back_menu_kb(lang)
    scheme_name = t(lang, "scheme", c["scheme"] or "other")
    lines = [f"<b>{esc(t(lang, 'bot', 'warning_title'))} · #{w['id']}</b>",
             f"<b>{esc(scheme_name)}</b> · {esc(t(lang, 'bot', 'warn_campaign', cid=w['campaign_id']))}",
             f"{esc(t(lang, 'bot', 'warning_state'))}: {esc(warn_state(lang, w['state']))} · "
             f"{esc(warn_mode(lang, w['mode']))}",
             esc(t(lang, "bot", "warn_created_at", date=dt(w["created_at"])))]
    if w["sent_at"]:
        lines.append(esc(t(lang, "bot", "warn_sent_at", date=dt(w["sent_at"]))))
    if w["recipients"] is not None:
        lines.append(esc(t(lang, "bot", "warn_recipients", n=w["recipients"] or 0)))
    if w["actor"]:
        lines.append(esc(t(lang, "bot", "warn_actor", actor=w["actor"])))
    lines.append(f"\n<b>{esc(t(lang, 'bot', 'text_ru'))}</b>\n{esc(w['text_ru'])}")
    lines.append(f"\n<b>{esc(t(lang, 'bot', 'text_uz'))}</b>\n{esc(w['text_uz'])}")
    body = "\n".join(lines)
    if prefix:
        body = f"{prefix}\n\n{body}"
    mk: list[list[InlineKeyboardButton]] = []
    if w["state"] == "queued":
        mk.append([btn(t(lang, "bot", "btn_send"), f"q:send:{wid}"),
                   btn(t(lang, "bot", "btn_reject"), f"q:rej:{wid}")])
        mk.append([btn(t(lang, "bot", "edit_ru"), f"q:eru:{wid}"),
                   btn(t(lang, "bot", "edit_uz"), f"q:euz:{wid}")])
        mk.append([btn(t(lang, "bot", "btn_queue"), "m:queue"), btn(t(lang, "bot", "back_campaign"), f"c:v:{c['id']}")])
    else:
        if w["state"] == "sent":
            mk.append([btn(t(lang, "bot", "btn_recall"), f"q:rec:{wid}")])
        mk.append([btn(t(lang, "bot", "queue_history"), "q:hist:0"),
                   btn(t(lang, "bot", "back_campaign"), f"c:v:{c['id']}")])
    mk.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
    return body, ikb(mk)


async def history_view(page: int, lang: str, sess: dict) -> tuple[str, InlineKeyboardMarkup]:
    all_done = [w for w in await STATE.repo.warnings_list(("sent", "recalled", "rejected"))
                if await campaign_for_bot(w["campaign_id"], sess)]
    pages = max(1, math.ceil(len(all_done) / HIST_PAGE))
    page = min(max(0, page), pages - 1)
    lines = [f"<b>{esc(t(lang, 'bot', 'history_title'))}</b>"]
    if pages > 1:
        lines.append(esc(t(lang, "bot", "page", page=page + 1, pages=pages)))
    rows = all_done[page * HIST_PAGE:(page + 1) * HIST_PAGE]
    if not rows:
        lines.append(esc(t(lang, "bot", "history_empty")))
    for w in rows:
        scheme_name = t(lang, "scheme", w["scheme"] or "other")
        when = w["sent_at"] if w["sent_at"] else w["created_at"]
        meta = f"{t(lang, 'bot', 'warn_campaign', cid=w['campaign_id'])} · {dt(when)} · " \
               f"{t(lang, 'bot', 'warn_recipients', n=w['recipients'] or 0)}"
        if w["actor"]:
            meta += f" · {t(lang, 'bot', 'warn_actor', actor=w['actor'])}"
        lines.append(f"• #{w['id']} <b>{esc(scheme_name)}</b> · {esc(warn_state(lang, w['state']))}\n  {esc(meta)}")
    mk: list[list[InlineKeyboardButton]] = []
    for w in rows:
        scheme_name = t(lang, "scheme", w["scheme"] or "other")
        row = [btn(clip(f"#{w['id']} {scheme_name}", 45), f"q:w:{w['id']}")]
        if w["state"] == "sent":
            row.append(btn(f"{t(lang, 'bot', 'btn_recall')} #{w['id']}", f"q:rec:{w['id']}"))
        mk.append(row)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(btn(t(lang, "bot", "btn_prev"), f"q:hist:{page - 1}"))
        if page < pages - 1:
            nav.append(btn(t(lang, "bot", "btn_next"), f"q:hist:{page + 1}"))
        if nav:
            mk.append(nav)
    mk.append([btn(t(lang, "bot", "btn_queue"), "m:queue"), btn(t(lang, "bot", "btn_menu"), "m:home")])
    return "\n".join(lines), ikb(mk)


# ---------------- analyst auth and text prompts (same accounts and scope as the web panel)
def make_bot_session(user) -> dict:
    brands = loads(user["org_brands"], []) if user["org_brands"] else []
    return {"u": user["login"], "org": user["org_id"], "kind": user["org_kind"] or "operator",
            "org_name": user["org_name"] or "Fraud Radar", "brands": brands, "role": user["role"],
            "ts": time.time()}


async def deny_cb(cq: CallbackQuery, lang: str) -> None:
    await cq.answer(t(lang, "bot", "access_denied"), show_alert=True)
    await safe_edit(cq, t(lang, "bot", "access_denied"), denied_markup(lang))


async def require_cb(cq: CallbackQuery, lang: str) -> dict | None:
    sess = auth(cq.from_user.id)
    if not sess:
        await deny_cb(cq, lang)
        return None
    return sess


def login_block_left(uid: int) -> int:
    now = time.time()
    fails = [t for t in LOGIN_FAILS.get(uid, []) if now - t < LOGIN_WINDOW]
    if fails:
        LOGIN_FAILS[uid] = fails
    else:
        LOGIN_FAILS.pop(uid, None)
    if len(fails) >= LOGIN_MAX:
        return max(1, math.ceil((fails[0] + LOGIN_WINDOW - now) / 60))
    return 0


def record_login_fail(uid: int) -> None:
    now = time.time()
    fails = [t for t in LOGIN_FAILS.get(uid, []) if now - t < LOGIN_WINDOW]
    fails.append(now)
    LOGIN_FAILS[uid] = fails


async def send_logged_in(m: Message, lang: str, user) -> None:
    uid = m.from_user.id
    LOGIN_FAILS.pop(uid, None)
    sess = make_bot_session(user)
    sess["ts"] = time.time()
    AUTH[uid] = sess
    clear_await(uid)
    await STATE.repo.log(user["login"], "login", org_id=user["org_id"])
    await ensure_reply_menu(m, lang)
    org = sess.get("org_name") or "Fraud Radar"
    await m.answer(f"{t(lang, 'bot', 'login_ok', login=user['login'], org=org)}\n\n{menu_text(lang)}",
                   reply_markup=main_menu_kb(lang, sess))


async def do_login(m: Message, lang: str, text: str) -> None:
    uid = m.from_user.id
    try:
        await m.delete()  # the message contains the password
    except Exception:  # noqa: BLE001 - deletion is best effort
        pass
    parts = text.strip().split(None, 1)
    login = parts[0].strip()[:40] if parts else ""
    left = login_block_left(uid)
    if left:
        await STATE.repo.log(login or "?", "login_failed")
        await m.answer(t(lang, "bot", "login_locked", min=left))
        return
    if len(parts) != 2:
        record_login_fail(uid)
        await STATE.repo.log("?", "login_failed")
        await m.answer(t(lang, "bot", "login_bad"))
        return
    login, password = parts[0].strip()[:40], parts[1]
    user = await STATE.repo.get_user(login)
    ok = False
    if user and user["pw_hash"]:
        try:
            ok = bcrypt.checkpw(password.encode("utf-8")[:72], user["pw_hash"].encode("utf-8"))
        except (ValueError, TypeError):
            ok = False
    if not ok:
        record_login_fail(uid)
        await STATE.repo.log(login or "?", "login_failed")
        await m.answer(t(lang, "bot", "login_bad"))
        return
    await send_logged_in(m, lang, user)


async def handle_await_input(m: Message, lang: str, a: dict, text: str) -> None:
    uid = m.from_user.id
    kind = a.get("kind")
    if kind == "login":
        await do_login(m, lang, text)
        return
    if kind == "scheme_search":
        clear_await(uid)
        body, markup = await schemes_view(lang, q=text.strip()[:100])
        await m.answer(body, reply_markup=markup)
        return
    sess = auth(uid)
    if not sess:
        clear_await(uid)
        await m.answer(t(lang, "bot", "access_denied"), reply_markup=denied_markup(lang))
        return
    if kind == "search":
        st = camp_state(uid)
        st["q"] = text.strip()[:100]
        st["page"] = 0
        clear_await(uid)
        body, markup = await campaigns_view(uid, lang, sess)
        await m.answer(body, reply_markup=markup)
        return
    if kind == "merge":
        cid = to_int(a.get("cid"))
        oid = to_int(text)
        clear_await(uid)
        if not cid or not oid or oid == cid or not await campaign_for_bot(cid, sess):
            body, markup = await campaign_card_view(cid or 0, lang, sess)
            if not cid or not await campaign_for_bot(cid, sess):
                body, markup = t(lang, "bot", "campaign_not_found"), back_menu_kb(lang)
            else:
                body = f"{t(lang, 'bot', 'merge_bad')}\n\n{body}"
            await m.answer(body, reply_markup=markup)
            return
        other = await campaign_for_bot(oid, sess)
        if not other:
            view = await campaign_card_view(cid, lang, sess)
            await m.answer(f"{t(lang, 'bot', 'merge_fail')}\n\n{view[0]}", reply_markup=view[1])
            return
        new = await STATE.engine.merge(cid, oid, sess["u"])
        if new:
            view = await campaign_card_view(new, lang, sess)
            head = t(lang, "bot", "merge_ok", a=cid, b=oid)
            await m.answer(f"{head}\n\n{view[0]}", reply_markup=view[1])
        else:
            view = await campaign_card_view(cid, lang, sess)
            await m.answer(f"{t(lang, 'bot', 'merge_fail')}\n\n{view[0]}", reply_markup=view[1])
        return
    if kind in ("edit_ru", "edit_uz"):
        wid = to_int(a.get("wid"))
        clear_await(uid)
        w, _c = await warning_accessible(wid, sess) if wid else (None, None)
        if not w:
            await m.answer(t(lang, "bot", "warn_not_found"), reply_markup=back_menu_kb(lang))
            return
        if w["state"] != "queued":
            body, markup = await warning_detail_view(wid, lang, sess)
            await m.answer(body, reply_markup=markup)
            return
        limit = int(settings.c("warning", "max_chars", 600))
        new_text = sanitize(text, limit)
        if not new_text.strip():
            set_await(uid, kind=kind, wid=wid)
            await m.answer(t(lang, "bot", "need_text"))
            return
        field = "text_ru" if kind == "edit_ru" else "text_uz"
        await STATE.repo.update_warning(wid, **{field: new_text})
        await STATE.repo.log(sess["u"], "warning_edited", "warning", wid,
                             {"field": "ru" if kind == "edit_ru" else "uz", "campaign": w["campaign_id"]}, sess.get("org"))
        body, markup = await warning_detail_view(wid, lang, sess, prefix=t(lang, "bot", "edit_saved"))
        await m.answer(body, reply_markup=markup)
        return
    clear_await(uid)
    await m.answer(t(lang, "bot", "need_text"))


# ---------------- commands
@router.message(CommandStart())
async def cmd_start(m: Message, command: CommandObject | None = None) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    payload = (command.args or "").strip() if command else ""
    if payload.startswith("link_"):
        login = await STATE.repo.consume_login_link(payload[5:].strip())
        user = await STATE.repo.get_user(login) if login else None
        if user:
            await send_logged_in(m, lang, user)
        else:
            await STATE.repo.log("?", "login_failed")
            await ensure_reply_menu(m, lang)
            await m.answer(t(lang, "bot", "login_link_bad"), reply_markup=main_menu_kb(lang, auth(m.from_user.id)))
        return
    await ensure_reply_menu(m, lang)
    await m.answer(f"{t(lang, 'ui', 'start')}\n\n{t(lang, 'ui', 'choose_lang')}", reply_markup=lang_kb())


@router.message(Command("lang"))
async def cmd_lang(m: Message) -> None:
    clear_await(m.from_user.id)
    await m.answer(t("uz", "ui", "choose_lang"), reply_markup=lang_kb())


@router.message(Command("help"))
async def cmd_help(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    await m.answer(t(lang, "ui", "help"), reply_markup=webapp_kb(lang))


@router.message(Command("stop"))
async def cmd_stop(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    await STATE.repo.unsubscribe(reporter_id(m.from_user.id))
    await m.answer(t(lang, "ui", "unsubscribed"))


@router.message(Command("menu"))
async def cmd_menu(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    await ensure_reply_menu(m, lang)
    await m.answer(menu_text(lang), reply_markup=main_menu_kb(lang, auth(m.from_user.id)))


@router.message(Command("profile"))
async def cmd_profile(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    await ensure_reply_menu(m, lang)
    await m.answer(f"{t(lang, 'ui', 'profile_intro')}\n\n{t(lang, 'ui', 'ask_age')}", reply_markup=age_kb(lang))


@router.message(Command("logout"))
async def cmd_logout(m: Message) -> None:
    uid = m.from_user.id
    clear_await(uid)
    lang = await user_lang(m.from_user)
    sess = auth(uid)
    AUTH.pop(uid, None)
    if sess:
        await STATE.repo.log(sess["u"], "logout", org_id=sess.get("org"))
    await m.answer(f"{t(lang, 'bot', 'logout_done')}\n\n{menu_text(lang)}", reply_markup=main_menu_kb(lang, None))


@router.message(Command("schemes"))
async def cmd_schemes(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    body, markup = await schemes_view(lang)
    await m.answer(body, reply_markup=markup)


@router.message(Command("campaigns"))
async def cmd_campaigns(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    sess = auth(m.from_user.id)
    if not sess:
        await m.answer(t(lang, "bot", "access_denied"), reply_markup=denied_markup(lang))
        return
    body, markup = await campaigns_view(m.from_user.id, lang, sess)
    await m.answer(body, reply_markup=markup)


@router.message(Command("regions"))
async def cmd_regions(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    if not auth(m.from_user.id):
        await m.answer(t(lang, "bot", "access_denied"), reply_markup=denied_markup(lang))
        return
    body, markup = await regions_view(lang)
    await m.answer(body, reply_markup=markup)


@router.message(Command("metrics"))
async def cmd_metrics(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    if not auth(m.from_user.id):
        await m.answer(t(lang, "bot", "access_denied"), reply_markup=denied_markup(lang))
        return
    body, markup = await metrics_view(lang)
    await m.answer(body, reply_markup=markup)


@router.message(Command("login"))
async def cmd_login(m: Message) -> None:
    uid = m.from_user.id
    clear_await(uid)
    lang = await user_lang(m.from_user)
    sess = auth(uid)
    if sess:
        await m.answer(t(lang, "bot", "login_already", login=sess["u"]), reply_markup=main_menu_kb(lang, sess))
        return
    await ensure_reply_menu(m, lang)
    set_await(uid, kind="login")
    await m.answer(t(lang, "bot", "login_prompt"), reply_markup=cancel_kb(lang))


@router.message(Command("cancel"))
async def cmd_cancel(m: Message) -> None:
    clear_await(m.from_user.id)
    lang = await user_lang(m.from_user)
    await m.answer(t(lang, "bot", "cancelled"))


@router.callback_query(F.data.startswith("lang:"))
async def cb_lang(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = "uz" if cq.data.split(":", 1)[1] == "uz" else "ru"
    clear_await(uid)
    await STATE.repo.set_reporter(reporter_id(uid), lang=lang)
    u = UI.setdefault(uid, {})
    if u.get("menu_kb") != lang and BOT and cq.message:
        u["menu_kb"] = lang
        try:
            await BOT.send_message(cq.message.chat.id, t(lang, "bot", "menu_bottom"), reply_markup=reply_menu_kb(lang))
        except TelegramBadRequest:
            pass
    await safe_edit(cq, f"{t(lang, 'ui', 'lang_set')}\n\n{t(lang, 'ui', 'start')}",
                    main_menu_kb(lang, auth(uid)))
    await cq.answer()


@router.callback_query(F.data.startswith("m:"))
async def cb_menu(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = await user_lang(cq.from_user)
    clear_await(uid)
    sess = auth(uid)
    data = cq.data
    if data == "m:check":
        rows: list[list[InlineKeyboardButton]] = []
        if settings.domain:
            rows.append([InlineKeyboardButton(text=t(lang, "ui", "open_app"),
                                              web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))])
        rows.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
        await safe_edit(cq, check_text(lang), ikb(rows))
    elif data == "m:schemes":
        body, markup = await schemes_view(lang)
        await safe_edit(cq, body, markup)
    elif data == "m:report":  # button on results sent before 20.12: never wipe the result, just say what happened
        await cq.answer(t(lang, "bot", "report_done"), show_alert=True)
        return
    elif data == "m:camp":
        if await require_cb(cq, lang) is None:
            return
        body, markup = await campaigns_view(uid, lang, sess)
        await safe_edit(cq, body, markup)
    elif data == "m:reg":
        if await require_cb(cq, lang) is None:
            return
        body, markup = await regions_view(lang)
        await safe_edit(cq, body, markup)
    elif data == "m:met":
        if await require_cb(cq, lang) is None:
            return
        body, markup = await metrics_view(lang)
        await safe_edit(cq, body, markup)
    elif data == "m:more":
        body, markup = await more_view(uid, lang, sess)
        await safe_edit(cq, body, markup)
    elif data == "m:profile":
        await safe_edit(cq, f"{t(lang, 'ui', 'profile_intro')}\n\n{t(lang, 'ui', 'ask_age')}", age_kb(lang))
    elif data == "m:csv":
        rows = await STATE.repo.aggregates()
        chat_id = cq.message.chat.id if cq.message else uid
        await send_doc(chat_id, "fraudradar_aggregates.csv", aggregates_csv(rows),
                       caption=t(lang, "bot", "csv_caption"))
        await cq.answer(t(lang, "bot", "csv_sent"))
        return
    elif data == "m:help":
        rows = []
        if settings.domain:
            rows.append([InlineKeyboardButton(text=t(lang, "bot", "btn_site"),
                                              web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))])
        rows.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
        await safe_edit(cq, t(lang, "ui", "help"), ikb(rows))
    elif data == "m:cancel":
        await safe_edit(cq, f"{t(lang, 'bot', 'cancelled')}\n\n{menu_text(lang)}", main_menu_kb(lang, sess))
    elif data == "m:sub":
        chat_id = cq.message.chat.id if cq.message else uid
        await STATE.repo.subscribe(reporter_id(uid), chat_id, lang)
        await safe_edit(cq, f"{t(lang, 'ui', 'subscribed')}\n\n{menu_text(lang)}", main_menu_kb(lang, sess))
    elif data == "m:unsub":
        await STATE.repo.unsubscribe(reporter_id(uid))
        await safe_edit(cq, f"{t(lang, 'ui', 'unsubscribed')}\n\n{menu_text(lang)}", main_menu_kb(lang, sess))
    elif data == "m:login":
        if sess:
            await safe_edit(cq, f"{t(lang, 'bot', 'login_already', login=sess['u'])}\n\n{menu_text(lang)}",
                            main_menu_kb(lang, sess))
        else:
            set_await(uid, kind="login")
            await safe_edit(cq, t(lang, "bot", "login_prompt"), cancel_kb(lang))
    elif data == "m:queue":
        if await require_cb(cq, lang) is None:
            return
        body, markup = await queue_view(lang, sess)
        await safe_edit(cq, body, markup)
    elif data == "m:log":
        if await require_cb(cq, lang) is None:
            return
        body, markup = await log_view(0, lang, sess)
        await safe_edit(cq, body, markup)
    else:
        await safe_edit(cq, menu_text(lang), main_menu_kb(lang, sess))
    await cq.answer()


@router.callback_query(F.data.startswith("s:"))
async def cb_schemes(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = await user_lang(cq.from_user)
    clear_await(uid)
    parts = cq.data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    if act == "v":
        sid = to_int(parts[2]) if len(parts) > 2 else None
        body, markup = await scheme_detail_view(sid or 0, lang)
        await safe_edit(cq, body, markup)
    elif act == "q":
        set_await(uid, kind="scheme_search")
        await safe_edit(cq, t(lang, "bot", "schemes_search_prompt"), cancel_kb(lang, "m:schemes"))
    elif act == "reset":
        body, markup = await schemes_view(lang)
        await safe_edit(cq, body, markup)
    await cq.answer()


@router.callback_query(F.data.startswith("c:"))
async def cb_campaigns(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = await user_lang(cq.from_user)
    clear_await(uid)
    sess = await require_cb(cq, lang)
    if sess is None:
        return
    parts = cq.data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    if act == "v":
        cid = to_int(parts[2]) if len(parts) > 2 else None
        body, markup = await campaign_card_view(cid or 0, lang, sess)
        await safe_edit(cq, body, markup)
    elif act == "st":
        status = parts[2] if len(parts) > 2 and parts[2] in ("live", "quiet", "all") else "live"
        st = camp_state(uid)
        st["status"], st["page"] = status, 0
        body, markup = await campaigns_view(uid, lang, sess)
        await safe_edit(cq, body, markup)
    elif act == "q":
        if await require_cb(cq, lang) is None:
            return
        set_await(uid, kind="search")
        await safe_edit(cq, t(lang, "bot", "search_prompt"), cancel_kb(lang, "m:camp"))
    elif act == "flt":
        if await require_cb(cq, lang) is None:
            return
        body, markup = filters_view(uid, lang)
        await safe_edit(cq, body, markup)
    elif act == "reset":
        camp_state(uid, reset=True)
        body, markup = await campaigns_view(uid, lang, sess)
        await safe_edit(cq, body, markup)
    elif act == "set":
        if await require_cb(cq, lang) is None:
            return
        field = parts[2] if len(parts) > 2 else ""
        val = parts[3] if len(parts) > 3 else ""
        st = camp_state(uid)
        if field == "scheme":
            st["scheme"] = "" if val == "all" else (val if val in FRAUD_SCHEMES else st.get("scheme", ""))
        elif field == "source":
            st["source"] = "" if val == "all" else (val if val in ("citizen", "channel", "dataset", "synthetic") else st.get("source", ""))
        elif field == "verdict":
            st["verdict"] = "" if val == "all" else (val if val in VERDICT_CODES else st.get("verdict", ""))
        elif field == "sort":
            st["sort"] = val if val in SORT_CODES else "last"
        st["page"] = 0
        body, markup = filters_view(uid, lang)
        await safe_edit(cq, body, markup)
    elif act == "pg":
        page = to_int(parts[2], 0) if len(parts) > 2 else 0
        camp_state(uid)["page"] = page or 0
        body, markup = await campaigns_view(uid, lang, sess)
        await safe_edit(cq, body, markup)
    elif act == "day":
        cid = to_int(parts[2]) if len(parts) > 2 else None
        body, markup = await daily_view(cid or 0, lang, sess)
        await safe_edit(cq, body, markup)
    elif act in ("sig", "ind", "gr", "demo", "con"):
        if await require_cb(cq, lang) is None:
            return
        cid = to_int(parts[2]) if len(parts) > 2 else None
        page = to_int(parts[3], 0) if len(parts) > 3 else 0
        if act == "sig":
            body, markup = await signals_view(cid or 0, page or 0, lang, sess)
        elif act == "ind":
            body, markup = await indicators_view(cid or 0, page or 0, lang, sess)
        elif act == "gr":
            body, markup = await graph_view(cid or 0, lang, sess)
        elif act == "demo":
            body, markup = await demo_view(cid or 0, lang, sess)
        else:
            body, markup = await contrib_view(cid or 0, lang, sess)
        await safe_edit(cq, body, markup)
    await cq.answer()


@router.callback_query(F.data.startswith("a:"))
async def cb_actions(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = await user_lang(cq.from_user)
    clear_await(uid)
    parts = cq.data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    if act == "logout":
        lsess = auth(uid)
        AUTH.pop(uid, None)
        if lsess:
            await STATE.repo.log(lsess["u"], "logout", org_id=lsess.get("org"))
        await safe_edit(cq, f"{t(lang, 'bot', 'logout_done')}\n\n{menu_text(lang)}", main_menu_kb(lang, None))
        await cq.answer()
        return
    sess = await require_cb(cq, lang)
    if sess is None:
        return
    if act == "verdict":
        cid = to_int(parts[2]) if len(parts) > 2 else None
        v = parts[3] if len(parts) > 3 else ""
        c = await campaign_for_bot(cid or 0, sess)
        if not c:
            await safe_edit(cq, t(lang, "bot", "campaign_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "campaign_not_found"), show_alert=True)
            return
        if v not in VERDICT_CODES:
            await cq.answer()
            return
        await STATE.engine.set_verdict(c["id"], v, sess["u"])
        body, markup = await campaign_card_view(c["id"], lang, sess)
        await safe_edit(cq, f"{t(lang, 'bot', 'verdict_ok', v=verdict_label(lang, v))}\n\n{body}", markup)
    elif act == "warn":
        cid = to_int(parts[2]) if len(parts) > 2 else None
        c = await campaign_for_bot(cid or 0, sess)
        if not c:
            await safe_edit(cq, t(lang, "bot", "campaign_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "campaign_not_found"), show_alert=True)
            return
        cid = c["id"]
        last = await STATE.repo.last_warning(cid)
        if last and last["state"] == "queued":
            body, markup = await queue_view(lang, sess)
            await safe_edit(cq, f"{t(lang, 'bot', 'warn_exists')}\n\n{body}", markup)
        else:
            ru, uz, gen = await STATE.warnings.compose(cid)
            wid = await STATE.repo.create_warning(cid, ru, uz, "analyst", "queued", sess["u"], gen)
            await STATE.repo.update_campaign(cid, warning_state="queued")
            if cid in STATE.engine.cstats:
                STATE.engine.cstats[cid]["warning_state"] = "queued"
            await STATE.repo.log(sess["u"], "warning_drafted", "warning", wid, {"campaign": cid}, sess.get("org"))
            body, markup = await queue_view(lang, sess)
            await safe_edit(cq, f"{t(lang, 'bot', 'warn_draft_ok')}\n\n{body}", markup)
    elif act == "merge":
        cid = to_int(parts[2]) if len(parts) > 2 else None
        c = await campaign_for_bot(cid or 0, sess)
        if not c:
            await safe_edit(cq, t(lang, "bot", "campaign_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "campaign_not_found"), show_alert=True)
            return
        set_await(uid, kind="merge", cid=c["id"])
        await safe_edit(cq, t(lang, "bot", "merge_prompt", cid=c["id"]), cancel_kb(lang, f"c:v:{c['id']}"))
    elif act == "split":
        sid = to_int(parts[2]) if len(parts) > 2 else None
        cid = to_int(parts[3]) if len(parts) > 3 else None
        c = await campaign_for_bot(cid or 0, sess)
        if not c:
            await safe_edit(cq, t(lang, "bot", "campaign_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "campaign_not_found"), show_alert=True)
            return
        sig_cid = await STATE.repo.val("SELECT campaign_id FROM signal WHERE id=?", (sid or 0,))
        ok = sig_cid == c["id"] and await STATE.engine.split(sid or 0, sess["u"])
        head = t(lang, "bot", "split_ok", sid=sid) if ok else t(lang, "bot", "split_fail")
        if await campaign_for_bot(c["id"], sess):
            body, markup = await campaign_card_view(c["id"], lang, sess)
            await safe_edit(cq, f"{head}\n\n{body}", markup)
        else:
            await safe_edit(cq, head, back_menu_kb(lang))
    elif act == "ex":
        fmt = parts[2] if len(parts) > 2 else ""
        cid = to_int(parts[3]) if len(parts) > 3 else None
        c = await campaign_for_bot(cid or 0, sess)
        if not c:
            await safe_edit(cq, t(lang, "bot", "campaign_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "campaign_not_found"), show_alert=True)
            return
        cid = c["id"]
        chat_id = cq.message.chat.id if cq.message else uid
        if fmt in ("csv", "json"):
            inds = [r for r in await STATE.repo.campaign_indicators(cid) if r["type"] in EXPORT_TYPES]
            await STATE.repo.log(sess["u"], "export_" + fmt, "campaign", cid, {"indicators": len(inds)}, sess.get("org"))
            meta = {"campaign_id": cid, "scheme": c["scheme"], "first_signal_at": c["first_signal_at"],
                    "last_signal_at": c["last_signal_at"], "signals": c["signal_count"], "reporters": c["reporter_count"],
                    "verdict": c["verdict"], "status": c["status"]}
            name = f"fraudradar_campaign_{cid}_indicators"
            if fmt == "json":
                payload = {"campaign": meta, "generated_at": int(time.time()), "source": "Fraud Radar",
                           "indicators": [{"type": r["type"], "value": r["value"], "first_seen": r["first"],
                                           "last_seen": r["last"], "signals": r["n"],
                                           "in_threat_feed": bool(r["in_feed"])} for r in inds]}
                data = orjson.dumps(payload, option=orjson.OPT_INDENT_2)
                filename = name + ".json"
            else:
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["type", "value", "first_seen", "last_seen", "signals", "in_threat_feed", "campaign_id", "scheme",
                            "campaign_first_signal", "campaign_last_signal", "campaign_signals"])
                for r in inds:
                    w.writerow([r["type"], r["value"], r["first"], r["last"], r["n"], int(r["in_feed"] or 0), cid, c["scheme"],
                                c["first_signal_at"], c["last_signal_at"], c["signal_count"]])
                data, filename = buf.getvalue(), name + ".csv"
            await send_doc(chat_id, filename, data, caption=t(lang, "bot", "export_caption", cid=cid))
        elif fmt == "graph":
            _, _, _, payload = await graph_payload(cid, sess)
            data = orjson.dumps(payload or {"elements": []}, option=orjson.OPT_INDENT_2)
            await STATE.repo.log(sess["u"], "export_graph", "campaign", cid,
                                 {"elements": len((payload or {}).get("elements", []))}, sess.get("org"))
            await send_doc(chat_id, f"fraudradar_campaign_{cid}_graph.json", data,
                           caption=t(lang, "bot", "graph_caption", cid=cid))
    await cq.answer()


@router.callback_query(F.data.startswith("q:"))
async def cb_queue_actions(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = await user_lang(cq.from_user)
    clear_await(uid)
    parts = cq.data.split(":")
    act = parts[1] if len(parts) > 1 else ""
    sess = await require_cb(cq, lang)
    if sess is None:
        return
    if act == "w":
        wid = to_int(parts[2]) if len(parts) > 2 else None
        body, markup = await warning_detail_view(wid or 0, lang, sess)
        await safe_edit(cq, body, markup)
    elif act == "hist":
        page = to_int(parts[2], 0) if len(parts) > 2 else 0
        body, markup = await history_view(page or 0, lang, sess)
        await safe_edit(cq, body, markup)
    elif act == "send":
        wid = to_int(parts[2]) if len(parts) > 2 else None
        w, _c = await warning_accessible(wid or 0, sess)
        if not w:
            await safe_edit(cq, t(lang, "bot", "warn_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "warn_not_found"), show_alert=True)
            return
        prefix = ""
        if w["state"] == "queued":
            n = await STATE.warnings.send(w["id"], sess["u"])
            prefix = t(lang, "bot", "sent_ok", n=n)
        body, markup = await warning_detail_view(w["id"], lang, sess, prefix=prefix)
        await safe_edit(cq, body, markup)
    elif act == "rej":
        wid = to_int(parts[2]) if len(parts) > 2 else None
        w, _c = await warning_accessible(wid or 0, sess)
        if not w:
            await safe_edit(cq, t(lang, "bot", "warn_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "warn_not_found"), show_alert=True)
            return
        prefix = ""
        if w["state"] == "queued":
            await STATE.warnings.reject(w["id"], sess["u"])
            prefix = t(lang, "bot", "rejected_ok")
        body, markup = await warning_detail_view(w["id"], lang, sess, prefix=prefix)
        await safe_edit(cq, body, markup)
    elif act == "rec":
        wid = to_int(parts[3]) if len(parts) > 3 else (to_int(parts[2]) if len(parts) > 2 else None)
        if len(parts) > 2 and parts[2] == "yes":
            w, _c = await warning_accessible(wid or 0, sess)
            if not w:
                await safe_edit(cq, t(lang, "bot", "warn_not_found"), back_menu_kb(lang))
                await cq.answer(t(lang, "bot", "warn_not_found"), show_alert=True)
                return
            if w["state"] != "sent":
                prefix = t(lang, "bot", "recall_none")
            else:
                n = await STATE.warnings.recall(w["id"], sess["u"])
                prefix = t(lang, "bot", "recall_ok", n=n)
            body, markup = await warning_detail_view(w["id"], lang, sess, prefix=prefix)
            await safe_edit(cq, body, markup)
        else:
            w, _c = await warning_accessible(wid or 0, sess)
            if not w:
                await safe_edit(cq, t(lang, "bot", "warn_not_found"), back_menu_kb(lang))
                await cq.answer(t(lang, "bot", "warn_not_found"), show_alert=True)
                return
            if w["state"] != "sent":
                body, markup = await warning_detail_view(w["id"], lang, sess, prefix=t(lang, "bot", "recall_none"))
                await safe_edit(cq, body, markup)
            else:
                body, _markup = await warning_detail_view(w["id"], lang, sess)
                markup = kb([[(t(lang, "bot", "btn_recall_yes"), f"q:rec:yes:{w['id']}")],
                             [(t(lang, "bot", "btn_back_to_warning"), f"q:w:{w['id']}")],
                             [(t(lang, "bot", "btn_menu"), "m:home")]])
                await safe_edit(cq, f"{body}\n\n{t(lang, 'bot', 'recall_confirm')}", markup)
    elif act in ("eru", "euz"):
        wid = to_int(parts[2]) if len(parts) > 2 else None
        w, _c = await warning_accessible(wid or 0, sess)
        if not w:
            await safe_edit(cq, t(lang, "bot", "warn_not_found"), back_menu_kb(lang))
            await cq.answer(t(lang, "bot", "warn_not_found"), show_alert=True)
            return
        if w["state"] != "queued":
            body, markup = await warning_detail_view(w["id"], lang, sess)
            await safe_edit(cq, body, markup)
        else:
            kind = "edit_ru" if act == "eru" else "edit_uz"
            set_await(uid, kind=kind, wid=w["id"])
            prompt = t(lang, "bot", "edit_ru_prompt" if act == "eru" else "edit_uz_prompt")
            await safe_edit(cq, prompt, kb([[(t(lang, "bot", "cancel"), f"q:w:{w['id']}")]]))
    await cq.answer()


# ---------------- signals and profile questions
@router.callback_query(F.data.startswith("l:"))
async def cb_log(cq: CallbackQuery) -> None:
    uid = cq.from_user.id
    lang = await user_lang(cq.from_user)
    clear_await(uid)
    sess = await require_cb(cq, lang)
    if sess is None:
        return
    parts = cq.data.split(":")
    page = to_int(parts[2], 0) if len(parts) > 2 else 0
    body, markup = await log_view(page or 0, lang, sess)
    await safe_edit(cq, body, markup)
    await cq.answer()


@router.message(F.text.func(lambda text: text.strip() in reply_menu_map()))
async def on_menu_button(m: Message) -> None:
    uid = m.from_user.id
    lang = await user_lang(m.from_user)
    clear_await(uid)
    code = reply_menu_map().get((m.text or "").strip(), "")
    sess = auth(uid)
    if code == "check":
        rows: list[list[InlineKeyboardButton]] = []
        if settings.domain:
            rows.append([InlineKeyboardButton(text=t(lang, "ui", "open_app"),
                                              web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))])
        rows.append([btn(t(lang, "bot", "btn_menu"), "m:home")])
        await m.answer(check_text(lang), reply_markup=ikb(rows))
        return
    if code == "schemes":
        body, markup = await schemes_view(lang)
    elif code in ("campaigns", "regions", "metrics") and not sess:
        await m.answer(t(lang, "bot", "access_denied"), reply_markup=denied_markup(lang))
        return
    elif code == "campaigns":
        body, markup = await campaigns_view(uid, lang, sess)
    elif code == "regions":
        body, markup = await regions_view(lang)
    elif code == "metrics":
        body, markup = await metrics_view(lang)
    else:
        body, markup = await more_view(uid, lang, sess)
    await m.answer(body, reply_markup=markup)


@router.message(F.text | F.photo | F.document | F.voice | F.audio | F.video_note | F.video)
async def on_signal(m: Message) -> None:
    if m.text and m.text.startswith("/"):
        return
    if m.text and m.text.strip() in reply_menu_map():
        return
    lang = await user_lang(m.from_user)
    a = get_await(m.from_user.id)
    if a:
        text = m.text or m.caption or ""
        if not text.strip():
            await m.answer(t(lang, "bot", "need_text"))
            return
        await handle_await_input(m, lang, a, text)
        return
    status = await m.answer(t(lang, "ui", "checking"))
    try:
        inp = await build_input(m, lang)
        if isinstance(inp, str):
            await status.edit_text(inp, reply_markup=webapp_kb(lang))
            return
        res, _ = await STATE.check(inp)
        await status.edit_text(format_result(res, lang),
                               reply_markup=result_kb(res, lang) if res.status == "ok" else None,
                               disable_web_page_preview=True)
        if res.status == "ok":
            await after_result(m, lang)
    except Exception:  # noqa: BLE001 - never show a stack trace to a citizen
        log.exception("signal handling failed")
        try:
            await status.edit_text(t(lang, "ui", "failed"))
        except TelegramBadRequest:
            pass


async def after_result(m: Message, lang: str) -> None:
    rid = reporter_id(m.from_user.id)
    r = await STATE.repo.ensure_reporter(rid, lang)
    if not r["asked_profile"]:
        await STATE.repo.set_reporter(rid, asked_profile=1)
        rows = [[(t(lang, "age", a), f"age:{a}") for a in AGE_GROUPS[:3]], [(t(lang, "age", a), f"age:{a}") for a in AGE_GROUPS[3:]],
                [(t(lang, "ui", "skip"), "age:skip")]]
        await m.answer(f"{t(lang, 'ui', 'profile_intro')}\n\n{t(lang, 'ui', 'ask_age')}", reply_markup=kb(rows))


@router.callback_query(F.data.startswith("age:"))
async def cb_age(cq: CallbackQuery) -> None:
    clear_await(cq.from_user.id)
    lang = await user_lang(cq.from_user)
    v = cq.data.split(":", 1)[1]
    if v in AGE_GROUPS:
        await STATE.repo.set_reporter(reporter_id(cq.from_user.id), age_group=v)
    rows = [[(t(lang, "gender", "male"), "gen:male"), (t(lang, "gender", "female"), "gen:female")], [(t(lang, "ui", "skip"), "gen:skip")]]
    await cq.message.edit_text(t(lang, "ui", "ask_gender"), reply_markup=kb(rows))
    await cq.answer()


@router.callback_query(F.data.startswith("gen:"))
async def cb_gender(cq: CallbackQuery) -> None:
    clear_await(cq.from_user.id)
    lang = await user_lang(cq.from_user)
    v = cq.data.split(":", 1)[1]
    if v in ("male", "female"):
        await STATE.repo.set_reporter(reporter_id(cq.from_user.id), gender=v)
    regs = [(t(lang, "region", r), f"reg:{r}") for r in REGIONS]
    rows = [regs[i:i + 2] for i in range(0, len(regs), 2)] + [[(t(lang, "ui", "skip"), "reg:skip")]]
    await cq.message.edit_text(t(lang, "ui", "ask_region"), reply_markup=kb(rows))
    await cq.answer()


@router.callback_query(F.data.startswith("reg:"))
async def cb_region(cq: CallbackQuery) -> None:
    clear_await(cq.from_user.id)
    lang = await user_lang(cq.from_user)
    v = cq.data.split(":", 1)[1]
    if v in REGIONS:
        await STATE.repo.set_reporter(reporter_id(cq.from_user.id), region=v)
    rows = [[(t(lang, "ui", "yes"), "sub:yes"), (t(lang, "ui", "no"), "sub:no")]]
    await cq.message.edit_text(f"{t(lang, 'ui', 'thanks')}\n\n{t(lang, 'ui', 'sub_offer')}", reply_markup=kb(rows))
    await cq.answer()


@router.callback_query(F.data.startswith("sub:"))
async def cb_sub(cq: CallbackQuery) -> None:
    clear_await(cq.from_user.id)
    lang = await user_lang(cq.from_user)
    if cq.data == "sub:yes":
        await STATE.repo.subscribe(reporter_id(cq.from_user.id), cq.message.chat.id, lang)
        await cq.message.edit_text(t(lang, "ui", "subscribed"))
    else:
        await cq.message.edit_text(t(lang, "ui", "not_subscribed"))
    await cq.answer()


@router.callback_query()
async def cb_unknown(cq: CallbackQuery) -> None:
    await cq.answer()


# ---------------- delivery for warnings
async def send_text(chat_id: int, text: str) -> str:
    if not BOT:
        return "error"
    for _ in range(2):
        try:
            await BOT.send_message(chat_id, text, parse_mode=None, disable_web_page_preview=True)
            return "ok"
        except TelegramForbiddenError:
            return "forbidden"
        except TelegramRetryAfter as e:
            await asyncio.sleep(min(e.retry_after, 10))
        except Exception:  # noqa: BLE001
            return "error"
    return "error"


# ---------------- lifecycle
async def feed(data: dict) -> None:
    if not (BOT and DP):
        return
    update = Update.model_validate(data, context={"bot": BOT})
    task = asyncio.create_task(DP.feed_update(BOT, update))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def start(state) -> None:
    global BOT, DP, STATE, _poll_task
    STATE = state
    if settings.bot_mode == "off" or not settings.bot_token:
        log.info("bot disabled")
        return
    BOT = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    DP = Dispatcher()
    DP.include_router(router)
    state.bot = BOT
    state.warnings.sender = send_text
    try:
        state.bot_username = (await BOT.get_me()).username
        await BOT.set_my_commands([
            BotCommand(command="start", description="Start / Boshlash"),
            BotCommand(command="menu", description="Меню / Menyu"),
            BotCommand(command="schemes", description="База схем / Sxemalar bazasi"),
            BotCommand(command="profile", description="Анкета / Anketa"),
            BotCommand(command="login", description="Вход для аналитика / Tahlilchi kirishi"),
            BotCommand(command="logout", description="Выход / Chiqish"),
            BotCommand(command="lang", description="Til / Язык"),
            BotCommand(command="stop", description="Obunani bekor qilish / Отписаться"),
            BotCommand(command="help", description="Yordam / Помощь"),
        ])
        if settings.domain:
            await BOT.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Fraud Radar", web_app=WebAppInfo(url=f"{settings.base_url}/")))
        if settings.bot_mode == "webhook":
            await BOT.set_webhook(f"{settings.base_url}/tg/webhook", secret_token=settings.webhook_secret,
                                  allowed_updates=["message", "callback_query"])
            log.info("webhook set")
        else:
            await BOT.delete_webhook(drop_pending_updates=False)
            _poll_task = asyncio.create_task(DP.start_polling(BOT, handle_signals=False, allowed_updates=["message", "callback_query"]))
            log.info("polling started")
    except Exception:  # noqa: BLE001 - the panel must keep working without Telegram
        log.exception("bot start failed")


async def stop() -> None:
    if _poll_task:
        await DP.stop_polling()
    if BOT:
        await BOT.session.close()

"""Telegram bot (aiogram 3): check signals, profile questions, subscription, warnings delivery."""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.types import (BotCommand, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp,
                           Message, Update, WebAppInfo)

from app.config import settings
from app.core.texts import t
from app.core.types import AGE_GROUPS, REGIONS, AnalysisResult, SignalInput

log = logging.getLogger("bot")
router = Router()
BOT: Bot | None = None
DP: Dispatcher | None = None
STATE = None
_tasks: set[asyncio.Task] = set()
_poll_task: asyncio.Task | None = None

EMOJI = {"A": "🟢", "B": "🟡", "C": "🔴", "N": "⚪"}


def reporter_id(user_id: int) -> str:
    return hashlib.sha256(f"{settings.reporter_salt}:{user_id}".encode()).hexdigest()[:32]


async def user_lang(user) -> str:
    r = await STATE.repo.get_reporter(reporter_id(user.id))
    if r and r["lang"] in ("ru", "uz"):
        return r["lang"]
    return "uz" if (user.language_code or "").startswith("uz") else "ru"


def kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=a, callback_data=b) for a, b in row] for row in rows])


def lang_kb() -> InlineKeyboardMarkup:
    return kb([[("O'zbekcha", "lang:uz"), ("Русский", "lang:ru")]])


def webapp_kb(lang: str) -> InlineKeyboardMarkup | None:
    if not settings.domain:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(lang, "ui", "open_app"),
                                                                       web_app=WebAppInfo(url=f"{settings.base_url}/?lang={lang}"))]])


def format_result(res: AnalysisResult, lang: str) -> str:
    e = html.escape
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
    lines = [f"{EMOJI[res.level]} <b>{e(t(lang, 'level', res.level))}</b>"]
    if res.level in ("B", "C"):
        lines.append(f"{e(t(lang, 'ui', 'scheme_label'))}: {e(t(lang, 'scheme', res.scheme))}")
        why = [r.text_uz if lang == "uz" else r.text_ru for r in res.reasons]
        if why:
            lines.append(f"{e(t(lang, 'ui', 'why_label'))}: {e('; '.join(why))}")
        if res.campaign_hint and res.campaign_hint.get("reporters", 0) > 1:
            lines.append(e(t(lang, "ui", "campaign_hint", n=res.campaign_hint["reporters"], days=res.campaign_hint["days"])))
        if res.apk:
            dang = ", ".join(res.apk.get("dangerous") or []) or "-"
            lines.append(f"APK: {e(res.apk.get('package') or '?')} · {e(dang)}")
        lines.append(f"\n<b>{e(t(lang, 'ui', 'todo_label'))}:</b> {e(t(lang, 'advice', res.scheme))}")
    else:
        lines.append(e(t(lang, "checked", "items")))
        lines.append(e(t(lang, "checked", "disclaimer")))
    return "\n".join(lines)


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


# ---------------- commands
@router.message(CommandStart())
async def cmd_start(m: Message) -> None:
    await m.answer(t("uz", "ui", "choose_lang"), reply_markup=lang_kb())


@router.message(Command("lang"))
async def cmd_lang(m: Message) -> None:
    await m.answer(t("uz", "ui", "choose_lang"), reply_markup=lang_kb())


@router.message(Command("help"))
async def cmd_help(m: Message) -> None:
    lang = await user_lang(m.from_user)
    await m.answer(t(lang, "ui", "help"), reply_markup=webapp_kb(lang))


@router.message(Command("stop"))
async def cmd_stop(m: Message) -> None:
    lang = await user_lang(m.from_user)
    await STATE.repo.unsubscribe(reporter_id(m.from_user.id))
    await m.answer(t(lang, "ui", "unsubscribed"))


@router.callback_query(F.data.startswith("lang:"))
async def cb_lang(cq: CallbackQuery) -> None:
    lang = cq.data.split(":", 1)[1]
    lang = "uz" if lang == "uz" else "ru"
    await STATE.repo.set_reporter(reporter_id(cq.from_user.id), lang=lang)
    await cq.message.edit_text(f"{t(lang, 'ui', 'lang_set')}\n\n{t(lang, 'ui', 'start')}", reply_markup=webapp_kb(lang))
    await cq.answer()


# ---------------- signals
@router.message(F.text | F.photo | F.document | F.voice | F.audio | F.video_note | F.video)
async def on_signal(m: Message) -> None:
    if m.text and m.text.startswith("/"):
        return
    lang = await user_lang(m.from_user)
    status = await m.answer(t(lang, "ui", "checking"))
    try:
        inp = await build_input(m, lang)
        if isinstance(inp, str):
            await status.edit_text(inp, reply_markup=webapp_kb(lang))
            return
        res, _ = await STATE.check(inp)
        await status.edit_text(format_result(res, lang), disable_web_page_preview=True)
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
    lang = await user_lang(cq.from_user)
    v = cq.data.split(":", 1)[1]
    if v in AGE_GROUPS:
        await STATE.repo.set_reporter(reporter_id(cq.from_user.id), age_group=v)
    rows = [[(t(lang, "gender", "male"), "gen:male"), (t(lang, "gender", "female"), "gen:female")], [(t(lang, "ui", "skip"), "gen:skip")]]
    await cq.message.edit_text(t(lang, "ui", "ask_gender"), reply_markup=kb(rows))
    await cq.answer()


@router.callback_query(F.data.startswith("gen:"))
async def cb_gender(cq: CallbackQuery) -> None:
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
    lang = await user_lang(cq.from_user)
    v = cq.data.split(":", 1)[1]
    if v in REGIONS:
        await STATE.repo.set_reporter(reporter_id(cq.from_user.id), region=v)
    rows = [[(t(lang, "ui", "yes"), "sub:yes"), (t(lang, "ui", "no"), "sub:no")]]
    await cq.message.edit_text(f"{t(lang, 'ui', 'thanks')}\n\n{t(lang, 'ui', 'sub_offer')}", reply_markup=kb(rows))
    await cq.answer()


@router.callback_query(F.data.startswith("sub:"))
async def cb_sub(cq: CallbackQuery) -> None:
    lang = await user_lang(cq.from_user)
    if cq.data == "sub:yes":
        await STATE.repo.subscribe(reporter_id(cq.from_user.id), cq.message.chat.id, lang)
        await cq.message.edit_text(t(lang, "ui", "subscribed"))
    else:
        await cq.message.edit_text(t(lang, "ui", "not_subscribed"))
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
        await BOT.set_my_commands([BotCommand(command="start", description="Start / Boshlash"),
                                   BotCommand(command="lang", description="Til / Язык"),
                                   BotCommand(command="stop", description="Obunani bekor qilish / Отписаться")])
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

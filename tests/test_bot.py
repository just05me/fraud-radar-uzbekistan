"""Bot handlers end to end with a fake Telegram session (no network)."""
import asyncio
import csv
import io
import json
import re
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime

import bcrypt
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app.bot import handlers
from app.core.types import SignalInput
from app.state import state

PW = "pw-test-123"
CLICK_WAVE = ("Click xavfsizlik xizmati: kartangiz 8600 1234 5678 9012 bloklandi, "
              "telefon +998 90 123 45 67, SMS kodni ayting https://click-uz.top/login")
OTHER_WAVE = "Kuniga 5% daromad! Investitsiya platformasi, kartaga 500 ming so'm o'tkazing, batafsil @trade_pro_uz"


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.documents = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name == "SendDocument":
            doc = getattr(method, "document", None)
            data = getattr(doc, "data", b"") if doc is not None else b""
            self.documents.append((getattr(doc, "filename", ""), data, getattr(method, "caption", "") or ""))
            return Message(message_id=100 + len(self.calls), date=datetime.now(), chat=Chat(id=7, type="private"),
                           text=getattr(method, "caption", "") or "").as_(bot)
        if name in ("SendMessage", "EditMessageText"):
            chat_id = getattr(method, "chat_id", None) or 7
            return Message(message_id=100 + len(self.calls), date=datetime.now(),
                           chat=Chat(id=int(chat_id), type="private"),
                           text=getattr(method, "text", "") or "").as_(bot)
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""


class Env:
    def __init__(self, bot, dp, session):
        self.bot, self.dp, self.session = bot, dp, session
        self.update_id = 0

    async def send(self, text, uid=7, lang="ru", chat_id=None):
        self.update_id += 1
        user = User(id=uid, is_bot=False, first_name="Test", language_code=lang)
        msg = Message(message_id=1000 + self.update_id, date=datetime.now(),
                      chat=Chat(id=chat_id or uid, type="private"), from_user=user, text=text).as_(self.bot)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, message=msg))

    async def click(self, data, uid=7, lang="ru", chat_id=None):
        self.update_id += 1
        user = User(id=uid, is_bot=False, first_name="Test", language_code=lang)
        msg = Message(message_id=1000 + self.update_id, date=datetime.now(),
                      chat=Chat(id=chat_id or uid, type="private"), from_user=user, text="callback").as_(self.bot)
        cq = CallbackQuery(id=str(self.update_id), from_user=user, chat_instance="ci", data=data, message=msg).as_(self.bot)
        await self.dp.feed_update(self.bot, Update(update_id=self.update_id, callback_query=cq))

    def messages(self):
        return [m for m in self.session.calls if type(m).__name__ in ("SendMessage", "EditMessageText")]

    def last_text(self):
        msgs = self.messages()
        return getattr(msgs[-1], "text", "") or "" if msgs else ""

    def last_markup(self):
        msgs = self.messages()
        return getattr(msgs[-1], "reply_markup", None) if msgs else None

    def callbacks(self, markup=None):
        markup = markup or self.last_markup()
        if not markup:
            return []
        return [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]

    def url_buttons(self, markup=None):
        markup = markup or self.last_markup()
        if not markup:
            return []
        return [b.url for row in markup.inline_keyboard for b in row if b.url]

    def reply_keyboards(self):
        out = []
        for m in self.session.calls:
            rm = getattr(m, "reply_markup", None)
            if rm is not None and hasattr(rm, "keyboard"):
                out.append([b.text for row in rm.keyboard for b in row])
        return out

    def alerts(self):
        return [getattr(m, "text", "") or "" for m in self.session.calls
                if type(m).__name__ == "AnswerCallbackQuery" and getattr(m, "text", None)]

    def sent_to(self, chat_id):
        return [getattr(m, "text", "") or "" for m in self.session.calls
                if type(m).__name__ == "SendMessage" and getattr(m, "chat_id", None) == chat_id]

    def documents(self):
        return self.session.documents

    async def drain(self):
        await asyncio.wait_for(state.queue.join(), 10)


def make_dp():
    # the module-level router can only be attached to one dispatcher at a time
    handlers.router._parent_router = None
    dp = Dispatcher()
    dp.include_router(handlers.router)
    return dp


@asynccontextmanager
async def bot_env(tmp_path):
    handlers.AUTH.clear()
    handlers.AWAIT.clear()
    handlers.UI.clear()
    handlers.LOGIN_FAILS.clear()
    handlers._tasks.clear()
    state._hits.clear()
    await state.init(tmp_path / "bot.db")
    session = FakeSession()
    bot = Bot("123456:TEST-TOKEN-abcdefghijklmnopqrstuvwxyz", session=session,
              default=DefaultBotProperties(parse_mode="HTML"))
    dp = make_dp()
    handlers.STATE, handlers.BOT, handlers.DP = state, bot, dp
    state.warnings.sender = handlers.send_text
    worker = asyncio.create_task(state.worker())
    env = Env(bot, dp, session)
    try:
        yield env
    finally:
        with suppress(Exception):
            await asyncio.wait_for(state.queue.join(), 10)
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        await state.close()
        handlers.STATE = handlers.BOT = handlers.DP = None
        handlers.AUTH.clear()
        handlers.AWAIT.clear()
        handlers.UI.clear()
        handlers._tasks.clear()


async def add_user(login, kind="operator", brands=(), role="admin"):
    org = await state.repo.ensure_org(f"{login} org", kind, list(brands))
    await state.repo.upsert_user(login, bcrypt.hashpw(PW.encode(), bcrypt.gensalt()).decode(), org, role)


async def seed_campaign(prefix, text=CLICK_WAVE, n=6, ts_base=None, reporters=False, enabled=True, source="citizen"):
    now = int(time.time()) if ts_base is None else ts_base
    old_enabled = state.warnings.enabled
    state.warnings.enabled = enabled
    ids = []
    for i in range(n):
        if reporters:
            await state.repo.set_reporter(f"{prefix}{i}", lang="ru",
                                          age_group="25_34" if i < 3 else "35_44",
                                          gender="male" if i % 2 else "female",
                                          region="tashkent_city" if i < 2 else "samarkand")
        body = f"{text} {i}"
        inp = SignalInput(source=source, channel="web", ts=now - 600 + i * 10, raw_type="text",
                          text=body, reporter_id=f"{prefix}{i}")
        res = state.analyzer.analyze_text(body, "citizen")
        sid = await state.process(inp, res, 1)
        ids.append(sid)
    state.warnings.enabled = old_enabled
    cid = await state.repo.val("SELECT campaign_id FROM signal WHERE id=?", (ids[-1],))
    assert cid, prefix
    return cid, ids


async def login(env, name, uid=7, lang="ru"):
    await env.send("/login", uid=uid, lang=lang)
    assert "логин" in env.last_text().lower() or "login" in env.last_text().lower()
    await env.send(f"{name} {PW}", uid=uid, lang=lang)
    assert name in env.last_text() and f"{name} org" in env.last_text()


def test_text_signal_gets_level_and_profile_question(tmp_path):
    async def go():
        await state.init(tmp_path / "bot.db")
        worker = asyncio.create_task(state.worker())  # main.py starts it in the lifespan
        try:
            await scenario()
        finally:
            worker.cancel()
            await state.close()

    async def scenario():
        session = FakeSession()
        bot = Bot("123456:TEST-TOKEN-abcdefghijklmnopqrstuvwxyz", session=session, default=DefaultBotProperties(parse_mode="HTML"))
        dp = make_dp()
        handlers.STATE, handlers.BOT, handlers.DP = state, bot, dp
        user = User(id=7, is_bot=False, first_name="Test", language_code="uz")
        chat = Chat(id=7, type="private")
        msg = Message(message_id=1, date=datetime.now(), chat=chat, from_user=user,
                      text="Hurmatli mijoz! Kartangiz bloklandi. SMS kodni ayting https://payme-uz.click").as_(bot)
        await dp.feed_update(bot, Update(update_id=1, message=msg))
        texts = [getattr(c, "text", "") or "" for c in session.calls]
        assert any("Tekshirilmoqda" in t or "Tekshir" in t or "…" in t for t in texts)
        assert any("Yuqori xavf" in t and "Kategoriya:" in t for t in texts), texts
        assert any("yosh" in t.lower() or "statistika" in t.lower() for t in texts), texts  # profile question follows
        # pressing an age button stores it
        cq = CallbackQuery(id="1", from_user=user, chat_instance="x", data="age:25_34", message=msg).as_(bot)
        await dp.feed_update(bot, Update(update_id=2, callback_query=cq))
        r = await state.repo.get_reporter(handlers.reporter_id(7))
        assert r["age_group"] == "25_34"
        await asyncio.wait_for(state.queue.join(), 5)
        # the slow phase stored it as a counted citizen report
        assert await state.repo.val("SELECT COUNT(*) FROM signal WHERE source='citizen' AND level='C'") == 1
    asyncio.run(go())


def test_bot_start_privacy_and_check_screen_texts(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            await env.send("/start", uid=101, lang="ru")
            text = env.last_text()
            assert "Не открывайте ссылки" in text and "не скачивайте файлы" in text and "перешлите их сюда" in text
            assert set(env.callbacks()) == {"lang:ru", "lang:uz"}

            await env.click("lang:uz", uid=101)
            assert "Endi tekshirish uchun xabar yuboring" in env.last_text()
            await env.send("/start", uid=101, lang="ru")
            text = env.last_text()
            assert "havolalarni ochmang" in text and "fayllarni yuklab olmang" in text and "shu yerga yuboring" in text

            await env.click("lang:ru", uid=101)
            await env.click("m:check", uid=101)
            text = env.last_text()
            assert "Ваши номера карт, телефонов и личные данные скрываем" in text
            assert "не скачивайте" in text.lower() and "не открывайте" in text.lower()

            await env.click("lang:uz", uid=101)
            await env.click("m:check", uid=101)
            text = env.last_text()
            assert "Karta va telefon raqamlaringiz hamda shaxsiy ma'lumotlaringizni yashiramiz" in text

            await env.send("/help", uid=101, lang="ru")
            text = env.last_text()
            assert "ochmang" in text.lower() and "yuklab olmang" in text.lower()
    asyncio.run(go())


def test_bot_public_screens_campaigns_regions_metrics_more(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            click_cid, _ = await seed_campaign("pubclick", CLICK_WAVE, n=6, reporters=True)
            broken, _ = await seed_campaign("pubold", OTHER_WAVE, n=6, ts_base=int(time.time()) - 9 * 86400)

            await env.send("/menu", uid=102, lang="ru")
            assert "Выберите раздел" in env.last_text()
            assert {"m:check", "m:schemes", "m:more"} <= set(env.callbacks())
            for hidden in ("m:camp", "m:reg", "m:met", "m:queue", "m:log"):
                assert hidden not in env.callbacks()

            # Regular user cannot open Campaigns, Regions, Metrics
            for cmd in ("/campaigns", "/regions", "/metrics"):
                await env.send(cmd, uid=102, lang="ru")
                assert "Нужен вход аналитика" in env.last_text()
            for cb in ("m:camp", "m:reg", "m:met", f"c:v:{click_cid}"):
                await env.click(cb, uid=102, lang="ru")
                assert "Нужен вход аналитика" in env.last_text()

            # Regular user can browse and search the 9-category Schemes Catalog
            await env.send("/schemes", uid=102, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert "База мошеннических схем" in text
            for sid in range(1, 10):
                assert f"s:v:{sid}" in cbs
            await env.click("s:v:1", uid=102, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert "Установка вредоносных программ" in text
            assert "Как работает схема?" in text and "Как распознать мошенничество?" in text and "Как защитить себя?" in text
            assert "m:check" in cbs
            await env.click("s:q", uid=102, lang="ru")
            await env.send("Telegram", uid=102, lang="ru")
            assert "Захват аккаунтов Telegram" in env.last_text()

            # Analyst can access Campaigns, Regions, Metrics
            await add_user("pub_analyst")
            await login(env, "pub_analyst", uid=102)
            await env.send("/campaigns", uid=102, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert "звонок или сообщение «от банка»" in text
            assert f"c:v:{click_cid}" in cbs and f"c:v:{broken}" not in cbs
            assert {"c:st:live", "c:st:quiet", "c:st:all"} <= set(cbs)

            await env.click("c:st:quiet", uid=102)
            assert "фейковый трейдинг и инвестиции" in env.last_text()
            await env.click("c:st:all", uid=102)
            assert "фейковый трейдинг и инвестиции" in env.last_text()
            assert "звонок или сообщение «от банка»" in env.last_text()

            await env.click("m:reg", uid=102)
            text, cbs = env.last_text(), env.callbacks()
            assert "По анкетам граждан" in text
            assert "Мошенничества в стране" in text and "SIAT 901" in text
            assert "По регионам" in text and "Выборка МВД" in text
            assert any(u.endswith("/opendata/aggregates.csv") for u in env.url_buttons())

            await env.click("m:met", uid=102)
            text = env.last_text()
            assert "Живые:" in text and "Сигналов на кампанию" in text
            assert "ROC AUC" in text and "Определение схемы" in text
            assert "m:more" in env.callbacks() and "m:home" in env.callbacks()

            await env.click("a:logout", uid=102, lang="ru")

            await env.click("m:more", uid=102)
            text, cbs = env.last_text(), env.callbacks()
            assert "Вы не подписаны на предупреждения" in text
            assert "Вход не выполнен" in text
            assert "m:sub" in cbs and "m:login" in cbs
            assert any(u.endswith("/opendata/aggregates.csv") for u in env.url_buttons())

            await env.click("m:sub", uid=102)
            rid = handlers.reporter_id(102)
            row = await state.repo.q1("SELECT chat_id, lang FROM subscriber WHERE reporter_id=?", (rid,))
            assert row and row["chat_id"] == 102 and row["lang"] == "ru"
            assert "вы подписаны на предупреждения" in env.last_text().lower()
            await env.click("m:more", uid=102)
            assert "Вы подписаны на предупреждения" in env.last_text()
            assert "m:unsub" in env.callbacks()
            await env.click("m:unsub", uid=102)
            assert await state.repo.val("SELECT COUNT(*) FROM subscriber WHERE reporter_id=?", (rid,), 0) == 0
            assert "отписаны" in env.last_text().lower()
    asyncio.run(go())


def test_bot_check_profile_and_subscription_callbacks(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            uid = 11
            await env.send(CLICK_WAVE, uid=uid, lang="ru")
            assert any("Высокий риск" in t and "Рекомендации" in t for t in
                       [getattr(m, "text", "") or "" for m in env.session.calls])
            assert any("s:v:" in d for m in env.session.calls for d in env.callbacks(getattr(m, "reply_markup", None)))
            # the profile question follows the check result as a separate bot message
            assert "Ваш возраст" in env.last_text()
            rid = handlers.reporter_id(uid)
            assert (await state.repo.get_reporter(rid))["asked_profile"] == 1

            await env.click("age:25_34", uid=uid, lang="ru")
            assert (await state.repo.get_reporter(rid))["age_group"] == "25_34"
            assert "Ваш пол" in env.last_text()
            await env.click("gen:female", uid=uid, lang="ru")
            assert (await state.repo.get_reporter(rid))["gender"] == "female"
            assert "Ваш регион" in env.last_text()
            await env.click("reg:samarkand", uid=uid, lang="ru")
            r = await state.repo.get_reporter(rid)
            assert r["region"] == "samarkand"
            assert "Присылать предупреждения" in env.last_text()
            assert {"sub:yes", "sub:no"} <= set(env.callbacks())
            await env.click("sub:yes", uid=uid, lang="ru")
            assert "подписаны" in env.last_text().lower()
            sub = await state.repo.q1("SELECT chat_id, lang FROM subscriber WHERE reporter_id=?", (rid,))
            assert sub and sub["chat_id"] == uid and sub["lang"] == "ru"

            await env.drain()
            assert await state.repo.val("SELECT COUNT(*) FROM signal WHERE source='citizen' AND channel='bot' AND level='C'") == 1
            assert await state.repo.val("SELECT COUNT(*) FROM signal WHERE reporter_id=? AND counted=1", (rid,)) == 1
    asyncio.run(go())


def test_bot_analyst_auth_denial_and_login_delete_password(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            click_cid, _ = await seed_campaign("authclick", CLICK_WAVE)
            await add_user("analyst1")

            await env.click("m:queue", uid=201, lang="ru")
            assert "Нужен вход аналитика" in env.last_text()
            assert any("Нужен вход аналитика" in a for a in env.alerts())
            await env.click(f"c:ind:{click_cid}:0", uid=201, lang="ru")
            assert "Нужен вход аналитика" in env.last_text()
            await env.click("m:log", uid=201, lang="ru")
            assert "Нужен вход аналитика" in env.last_text()

            await env.send("/login", uid=201, lang="ru")
            assert "логин и пароль" in env.last_text().lower()
            before = len(env.session.calls)
            await env.send("analyst1 wrong-password", uid=201, lang="ru")
            assert "Неверный логин или пароль" in env.last_text()
            assert any(type(c).__name__ == "DeleteMessage" for c in env.session.calls[before:])
            assert handlers.auth(201) is None
            assert await state.repo.q1("SELECT action FROM action_log WHERE actor='analyst1' AND action='login_failed'")

            await env.click("m:login", uid=201, lang="ru")
            assert "логин и пароль" in env.last_text().lower()
            before = len(env.session.calls)
            await env.send(f"analyst1 {PW}", uid=201, lang="ru")
            assert any(type(c).__name__ == "DeleteMessage" for c in env.session.calls[before:])
            assert "analyst1" in env.last_text() and "analyst1 org" in env.last_text()
            sess = handlers.auth(201)
            assert sess and sess["u"] == "analyst1" and sess["kind"] == "operator" and sess["brands"] == []
            assert await state.repo.q1("SELECT action FROM action_log WHERE actor='analyst1' AND action='login'")

            await env.click("m:more", uid=201, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert "Аналитик: analyst1" in text
            assert {"m:queue", "m:log", "a:logout"} <= set(cbs)
            await env.send("/login", uid=201, lang="ru")
            assert "уже вошли как analyst1" in env.last_text()
            await env.click("a:logout", uid=201, lang="ru")
            assert handlers.auth(201) is None
            assert "вышли" in env.last_text().lower()
            await env.click("m:queue", uid=201, lang="ru")
            assert "Нужен вход аналитика" in env.last_text()
    asyncio.run(go())


def test_bot_analyst_campaign_list_filters_search_and_card(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            click_cid, _ = await seed_campaign("listclick", CLICK_WAVE, n=6)
            other_cid, _ = await seed_campaign("listother", OTHER_WAVE, n=7)
            await add_user("analyst2")
            await login(env, "analyst2", uid=202)

            await env.send("/campaigns", uid=202, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert f"#{click_cid}" in text and f"#{other_cid}" in text
            assert "звонок или сообщение «от банка»" in text and "фейковый трейдинг и инвестиции" in text
            assert {"c:q", "c:flt", "c:reset"} <= set(cbs)
            assert "реальная" not in text.lower() and "не проверена" in text.lower()

            await env.click("c:q", uid=202)
            assert "номер кампании" in env.last_text().lower()
            await env.send("click-uz.top", uid=202, lang="ru")
            assert "звонок или сообщение «от банка»" in env.last_text()
            assert "фейковый трейдинг и инвестиции" not in env.last_text()
            assert "Поиск: click-uz.top" in env.last_text()

            await env.click("c:reset", uid=202)
            assert "фейковый трейдинг и инвестиции" in env.last_text()

            await env.click("c:flt", uid=202)
            assert "Фильтры кампаний" in env.last_text()
            filter_cbs = env.callbacks()
            assert "c:set:scheme:bank_call" in filter_cbs
            assert "c:set:source:citizen" in filter_cbs and "c:set:source:synthetic" in filter_cbs
            assert "c:set:verdict:real" in filter_cbs and "c:set:sort:signals" in filter_cbs

            await env.click("c:set:scheme:bank_call", uid=202)
            assert "c:set:scheme:bank_call" in env.callbacks()
            await env.click("m:camp", uid=202)
            text = env.last_text()
            assert "звонок или сообщение «от банка»" in text and "фейковый трейдинг и инвестиции" not in text

            await env.click("c:flt", uid=202)
            await env.click("c:set:scheme:all", uid=202)
            await env.click("c:set:source:synthetic", uid=202)
            await env.click("m:camp", uid=202)
            assert "Пока нет кампаний" in env.last_text()
            await env.click("c:reset", uid=202)

            await env.click("c:flt", uid=202)
            await env.click("c:set:sort:signals", uid=202)
            assert handlers.camp_state(202)["sort"] == "signals"
            await env.click("m:camp", uid=202)
            assert "фейковый трейдинг и инвестиции" in env.last_text()

            await env.click(f"a:verdict:{click_cid}:real", uid=202)
            assert await state.repo.val("SELECT verdict FROM campaign WHERE id=?", (click_cid,)) == "real"
            await env.click("c:flt", uid=202)
            await env.click("c:set:verdict:false", uid=202)
            await env.click("m:camp", uid=202)
            assert "Пока нет кампаний" in env.last_text()
            await env.click("c:reset", uid=202)

            await env.click(f"c:v:{click_cid}", uid=202)
            text, cbs = env.last_text(), env.callbacks()
            assert f"#{click_cid}" in text and "звонок или сообщение «от банка»" in text
            assert "Предупреждение:" in text and "Авто-рассылка:" in text
            assert "вредоносный индикатор" in text and "уровень C" in text and "граждан" in text
            assert "Почему высокий риск" not in text  # details live on their own screens
            for data in (f"c:day:{click_cid}", f"c:sig:{click_cid}:0", f"c:ind:{click_cid}:0",
                         f"c:gr:{click_cid}", f"c:demo:{click_cid}", f"c:con:{click_cid}",
                         f"a:ex:csv:{click_cid}", f"a:ex:json:{click_cid}", f"a:merge:{click_cid}"):
                assert data in cbs, data
            assert any(data.startswith(f"a:verdict:{click_cid}:") for data in cbs)
            # the auto-created queued warning opens the queue; no duplicate draft button
            assert "m:queue" in cbs and f"a:warn:{click_cid}" not in cbs
    asyncio.run(go())


def test_bot_analyst_campaign_detail_screens_and_exports(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            cid, sids = await seed_campaign("detail", CLICK_WAVE, n=6, reporters=True)
            await add_user("analyst3")
            await login(env, "analyst3", uid=203)

            await env.click(f"c:ind:{cid}:0", uid=203)
            text, cbs = env.last_text(), env.callbacks()
            assert "Индикаторы" in text and "click-uz.top" in text
            assert "домен" in text and "ссылка" in text
            assert f"a:ex:csv:{cid}" in cbs and f"a:ex:json:{cid}" in cbs
            assert f"c:v:{cid}" in cbs

            await env.click(f"c:sig:{cid}:0", uid=203)
            text, cbs = env.last_text(), env.callbacks()
            assert "Сигналы" in text and "1/2" in text
            assert f"c:sig:{cid}:1" in cbs
            split_buttons = [d for d in cbs if d.startswith("a:split:")]
            assert len(split_buttons) == 5 and all(d.endswith(f":{cid}") for d in split_buttons)
            await env.click(f"c:sig:{cid}:1", uid=203)
            assert "2/2" in env.last_text() and f"c:sig:{cid}:0" in env.callbacks()
            assert len([d for d in env.callbacks() if d.startswith("a:split:")]) == 1

            await env.click(f"c:gr:{cid}", uid=203)
            text, cbs = env.last_text(), env.callbacks()
            assert "Связи сигналов и реквизитов" in text
            assert "click-uz.top" in text and f"a:ex:graph:{cid}" in cbs
            assert f"c:v:{cid}" in cbs

            await env.click(f"a:ex:graph:{cid}", uid=203)
            assert len(env.documents()) == 1
            fname, raw, caption = env.documents()[-1]
            assert fname == f"fraudradar_campaign_{cid}_graph.json" and f"#{cid}" in caption
            payload = json.loads(raw.decode())
            assert any(e["data"].get("kind") == "signal" for e in payload["elements"])
            assert any(e["data"].get("kind") == "domain" for e in payload["elements"])

            await env.click(f"a:ex:csv:{cid}", uid=203)
            fname, raw, caption = env.documents()[-1]
            assert fname == f"fraudradar_campaign_{cid}_indicators.csv" and f"#{cid}" in caption
            rows = list(csv.DictReader(io.StringIO(raw.decode())))
            assert rows and any(r["value"] == "click-uz.top" for r in rows)
            assert "in_threat_feed" in rows[0] and "campaign_id" in rows[0]

            await env.click(f"a:ex:json:{cid}", uid=203)
            fname, raw, caption = env.documents()[-1]
            assert fname == f"fraudradar_campaign_{cid}_indicators.json" and f"#{cid}" in caption
            js = json.loads(raw.decode())
            assert js["campaign"]["campaign_id"] == cid and js["campaign"]["scheme"] == "bank_call"
            assert any(i["value"] == "click-uz.top" for i in js["indicators"])
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='export_csv' AND actor='analyst3'") == 1
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='export_json' AND actor='analyst3'") == 1

            await env.click(f"c:day:{cid}", uid=203)
            assert "Сигналы по дням" in env.last_text() and re.search(r"\d{4}-\d{2}-\d{2}: 6 сигналов", env.last_text())

            await env.click(f"c:demo:{cid}", uid=203)
            text = env.last_text()
            assert "Кто сообщает" in text and "Возраст" in text and "Пол" in text and "Регион" in text
            assert "25-34" in text and "Мужской" in text and "г. Ташкент" in text

            await env.click(f"c:con:{cid}", uid=203)
            text = env.last_text()
            assert "Почему высокий риск" in text and "Нет данных о вкладе признаков" not in text
            assert re.search(r": -?\d+\.\d{2}", text)
    asyncio.run(go())


def test_bot_analyst_merge_split_and_verdict(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            click_cid, click_sids = await seed_campaign("actclick", CLICK_WAVE, n=6)
            other_cid, _ = await seed_campaign("actother", OTHER_WAVE, n=6)
            await add_user("analyst4")
            await login(env, "analyst4", uid=204)

            await env.click(f"a:verdict:{click_cid}:real", uid=204)
            assert await state.repo.val("SELECT verdict FROM campaign WHERE id=?", (click_cid,)) == "real"
            assert "Вердикт сохранён" in env.last_text() and "Реальная" in env.last_text()
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='verdict' AND actor='analyst4'") == 1
            await env.click(f"a:verdict:{click_cid}:false", uid=204)
            assert await state.repo.val("SELECT verdict FROM campaign WHERE id=?", (click_cid,)) == "false"
            await env.click(f"a:verdict:{click_cid}:unchecked", uid=204)
            assert await state.repo.val("SELECT verdict FROM campaign WHERE id=?", (click_cid,)) == "unchecked"

            sid = click_sids[0]
            await env.click(f"a:split:{sid}:{click_cid}", uid=204)
            assert "Сигнал #" in env.last_text() and "отделён" in env.last_text()
            assert await state.repo.val("SELECT campaign_id FROM signal WHERE id=?", (sid,)) is None
            assert await state.repo.val("SELECT signal_count FROM campaign WHERE id=?", (click_cid,)) == 5
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='split' AND actor='analyst4'") == 1
            log_payload = await state.repo.val("SELECT payload FROM action_log WHERE action='split' AND actor='analyst4'")
            assert json.loads(log_payload)["campaign"] == click_cid

            await env.click(f"a:merge:{click_cid}", uid=204)
            assert "номер кампании" in env.last_text().lower() and "объединения" in env.last_text().lower()
            await env.send(f"#{other_cid}", uid=204, lang="ru")
            assert "Кампании объединены" in env.last_text()
            assert await state.repo.val("SELECT merged_into FROM campaign WHERE id=?", (other_cid,)) == click_cid
            assert await state.repo.val("SELECT signal_count FROM campaign WHERE id=?", (click_cid,)) == 11
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='merge' AND actor='analyst4'") == 1

            # the merged campaign resolves through the old id and opens the kept card
            await env.click(f"c:v:{other_cid}", uid=204)
            assert f"#{click_cid}" in env.last_text()
            await env.click(f"a:merge:{click_cid}", uid=204)
            await env.send(f"#{click_cid}", uid=204, lang="ru")
            assert "Неверный номер кампании" in env.last_text()
            await env.click(f"a:split:999999:{click_cid}", uid=204)
            assert "Не удалось отделить сигнал" in env.last_text()
    asyncio.run(go())


def test_bot_analyst_warning_queue_edit_send_recall_reject_history(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            cid1, _ = await seed_campaign("wqclick", CLICK_WAVE, n=6)
            cid2, _ = await seed_campaign("wqother", OTHER_WAVE, n=6)
            await state.repo.subscribe("sub-a", 501, "ru")
            await state.repo.subscribe("sub-b", 502, "uz")
            await add_user("analyst5")
            await login(env, "analyst5", uid=205)
            wid1 = await state.repo.val("SELECT id FROM warning WHERE campaign_id=? AND state='queued' ORDER BY id DESC", (cid1,))
            wid2 = await state.repo.val("SELECT id FROM warning WHERE campaign_id=? AND state='queued' ORDER BY id DESC", (cid2,))
            assert wid1 and wid2

            await env.click("m:queue", uid=205)
            text, cbs = env.last_text(), env.callbacks()
            assert "Подписчиков: 2" in text
            assert "уровень C от 70%" in text and "граждан от 10" in text
            assert f"q:w:{wid1}" in cbs and f"q:w:{wid2}" in cbs and "q:hist:0" in cbs

            await env.click(f"q:w:{wid1}", uid=205)
            text, cbs = env.last_text(), env.callbacks()
            assert f"#{wid1}" in text and "в очереди" in text and "аналитик" in text
            assert {"q:send:" + str(wid1), "q:rej:" + str(wid1),
                    "q:eru:" + str(wid1), "q:euz:" + str(wid1)} <= set(cbs)

            await env.click(f"q:eru:{wid1}", uid=205)
            assert "русском" in env.last_text().lower()
            await env.send("Осторожно! Карта 8600 1234 5678 9012 и телефон +998 90 123 45 67 - поддельный сайт",
                           uid=205, lang="ru")
            stored = await state.repo.get_warning(wid1)
            assert stored["text_ru"] == "Осторожно! Карта *** и телефон *** - поддельный сайт"
            assert "8600" not in stored["text_ru"] and "Текст обновлён" in env.last_text()

            await env.click(f"q:euz:{wid1}", uid=205)
            assert "узбекском" in env.last_text().lower()
            await env.send("Ehtiyot bo'ling! Karta 8600 1234 5678 9012 - soxta sayt", uid=205, lang="ru")
            stored = await state.repo.get_warning(wid1)
            assert stored["text_uz"] == "Ehtiyot bo'ling! Karta *** - soxta sayt"
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='warning_edited' AND object_id=?", (wid1,)) == 2

            subs_before = len(env.sent_to(501)) + len(env.sent_to(502))
            await env.click(f"q:send:{wid1}", uid=205)
            assert "Отправлено: 2 получателей" in env.last_text()
            w = await state.repo.get_warning(wid1)
            assert w["state"] == "sent" and w["recipients"] == 2
            ru_msg = env.sent_to(501)[-1]
            uz_msg = env.sent_to(502)[-1]
            assert "Предупреждение Fraud Radar" in ru_msg and stored["text_ru"] in ru_msg
            assert "Fraud Radar ogohlantirishi" in uz_msg and stored["text_uz"] in uz_msg
            assert "8600" not in ru_msg and "8600" not in uz_msg
            assert f"q:rec:{wid1}" in env.callbacks()

            after_send = len(env.session.calls)
            await env.click(f"q:rec:{wid1}", uid=205)
            assert "Всем получателям уйдёт исправление" in env.last_text()
            assert f"q:rec:yes:{wid1}" in env.callbacks()
            assert len(env.session.calls) > after_send  # confirmation screen edited
            assert len(env.sent_to(501)) + len(env.sent_to(502)) == subs_before + 2  # no recall message yet

            await env.click(f"q:rec:yes:{wid1}", uid=205)
            w = await state.repo.get_warning(wid1)
            assert w["state"] == "recalled"
            assert "Отозвано, исправление ушло 2 получателям" in env.last_text()
            assert "Исправление Fraud Radar" in env.sent_to(501)[-1]
            assert "Fraud Radar tuzatishi" in env.sent_to(502)[-1]
            sent_after_recall = len(env.sent_to(501)) + len(env.sent_to(502))
            await env.click(f"q:rec:yes:{wid1}", uid=205)
            assert "Отзывать нечего" in env.last_text()
            assert len(env.sent_to(501)) + len(env.sent_to(502)) == sent_after_recall

            await env.click(f"q:rej:{wid2}", uid=205)
            assert "Предупреждение отклонено" in env.last_text()
            assert await state.repo.val("SELECT state FROM warning WHERE id=?", (wid2,)) == "rejected"
            assert len(env.sent_to(501)) + len(env.sent_to(502)) == sent_after_recall

            # after a rejection the card offers a fresh draft and the handler creates a new queued warning
            await env.click(f"a:warn:{cid2}", uid=205)
            assert "Черновик предупреждения в очереди" in env.last_text()
            wid3 = await state.repo.val("SELECT id FROM warning WHERE campaign_id=? ORDER BY id DESC", (cid2,))
            assert wid3 > wid2 and await state.repo.val("SELECT state FROM warning WHERE id=?", (wid3,)) == "queued"
            assert await state.repo.val("SELECT COUNT(*) FROM action_log WHERE action='warning_drafted' AND object_id=?", (wid3,)) == 1
            await env.click(f"a:warn:{cid2}", uid=205)
            assert "уже в очереди" in env.last_text()

            await env.click("q:hist:0", uid=205)
            text, cbs = env.last_text(), env.callbacks()
            assert "История предупреждений" in text
            assert f"#{wid1}" in text and f"#{wid2}" in text and f"q:w:{wid1}" in cbs
            for _ in range(8):
                await state.repo.create_warning(cid2, "t", "t", "analyst", "rejected", "tester", "template")
            await env.click("q:hist:0", uid=205)
            assert "1/2" in env.last_text() and "q:hist:1" in env.callbacks()
            await env.click("q:hist:1", uid=205)
            assert "2/2" in env.last_text() and "q:hist:0" in env.callbacks()

            await state.repo.log("system", "warning_analyst", "warning", 900, {"campaign": 900})
            await env.click("m:log", uid=205)
            text, cbs = env.last_text(), env.callbacks()
            assert "Журнал" in text
            assert "предупреждение отправлено" in text and "предупреждение отозвано" in text
            assert "предупреждение отклонено" in text and "черновик предупреждения" in text
            assert "предупреждение аналитику" in text and "неудачный вход" not in text
            assert "получателей: 2" in text and "подписчиков: 2" in text
            assert "l:pg:1" in cbs
            for _ in range(12):
                await state.repo.log("tester", "login")
            await env.click("m:log", uid=205)
            assert "1/" in env.last_text() and "l:pg:1" in env.callbacks()
            await env.click("l:pg:1", uid=205)
            assert "2/" in env.last_text() and "l:pg:0" in env.callbacks()
    asyncio.run(go())


def test_bot_bank_scope_and_operator_scope(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            click_cid, _ = await seed_campaign("bankclick", CLICK_WAVE, n=6)
            other_cid, _ = await seed_campaign("bankother", OTHER_WAVE, n=6)
            await add_user("bank1", kind="bank", brands=["click"])
            await add_user("operator1")
            click_wid = await state.repo.val("SELECT id FROM warning WHERE campaign_id=? AND state='queued'", (click_cid,))
            other_wid = await state.repo.val("SELECT id FROM warning WHERE campaign_id=? AND state='queued'", (other_cid,))
            assert click_wid and other_wid

            await login(env, "bank1", uid=206)
            assert handlers.auth(206)["brands"] == ["click"]
            await env.send("/campaigns", uid=206, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert "звонок или сообщение «от банка»" in text
            assert "фейковый трейдинг и инвестиции" not in text
            assert f"c:v:{click_cid}" in cbs and f"c:v:{other_cid}" not in cbs

            await env.click(f"c:v:{other_cid}", uid=206)
            assert "Кампания не найдена или недоступна" in env.last_text()
            await env.click(f"c:ind:{other_cid}:0", uid=206)
            assert "Кампания не найдена или недоступна" in env.last_text()
            await env.click(f"a:ex:csv:{other_cid}", uid=206)
            assert "Кампания не найдена или недоступна" in env.last_text()
            assert env.documents() == []

            await env.click(f"a:ex:csv:{click_cid}", uid=206)
            assert len(env.documents()) == 1
            fname, raw, _ = env.documents()[-1]
            assert fname == f"fraudradar_campaign_{click_cid}_indicators.csv"
            assert b"click-uz.top" in raw

            await env.click("m:queue", uid=206)
            text, cbs = env.last_text(), env.callbacks()
            assert f"q:w:{click_wid}" in cbs and f"q:w:{other_wid}" not in cbs
            assert "звонок или сообщение «от банка»" in text
            assert "фейковый трейдинг и инвестиции" not in text
            await env.click("q:hist:0", uid=206)
            assert "История пуста" in env.last_text()

            await env.click("a:logout", uid=206)
            assert handlers.auth(206) is None
            await env.click("m:queue", uid=206)
            assert "Нужен вход аналитика" in env.last_text()

            await login(env, "operator1", uid=206)
            await env.send("/campaigns", uid=206, lang="ru")
            text, cbs = env.last_text(), env.callbacks()
            assert f"c:v:{click_cid}" in cbs and f"c:v:{other_cid}" in cbs
            assert "фейковый трейдинг и инвестиции" in text
            await env.click(f"c:v:{other_cid}", uid=206)
            assert f"#{other_cid}" in env.last_text()
            await env.click("m:queue", uid=206)
            cbs = env.callbacks()
            assert f"q:w:{click_wid}" in cbs and f"q:w:{other_wid}" in cbs
    asyncio.run(go())


def test_bot_reply_menu_buttons_never_checked_and_public_synthetic_card_and_csv(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            # 1. ReplyKeyboard menu buttons (RU and UZ) must never trigger signal analysis
            await env.send("/start", uid=301, lang="ru")
            assert any(["Проверка", "База схем", "Ещё"] == kb for kb in env.reply_keyboards())

            for btn_text, expected in [
                ("Проверка", "Пришлите сюда"),
                ("База схем", "База мошеннических схем"),
                ("Ещё", "Язык"),
            ]:
                await env.send(btn_text, uid=301, lang="ru")
                assert expected in env.last_text(), (btn_text, env.last_text())

            await env.click("lang:uz", uid=301)
            for btn_text, expected in [
                ("Tekshirish", "shu yerga yuboring"),
                ("Sxemalar bazasi", "Firibgarlik sxemalari bazasi"),
                ("Yana", "Til"),
            ]:
                await env.send(btn_text, uid=301, lang="uz")
                assert expected in env.last_text(), (btn_text, env.last_text())
            await env.click("lang:ru", uid=301)

            # Pressing a menu button while awaiting login cancels the prompt and opens the screen
            await env.send("/login", uid=301, lang="ru")
            assert handlers.get_await(301) is not None
            await env.send("База схем", uid=301, lang="ru")
            assert handlers.get_await(301) is None
            assert "База мошеннических схем" in env.last_text()

            await env.drain()
            assert await state.repo.val("SELECT COUNT(*) FROM signal", (), 0) == 0

            # 2. Synthetic campaign card (for analyst): synthetic badge present
            synth_cid, _ = await seed_campaign("synth", CLICK_WAVE + " @scam_bot_uz", n=10, reporters=True, source="synthetic")
            await add_user("csv_analyst")
            await login(env, "csv_analyst", uid=301)
            await env.click(f"c:v:{synth_cid}", uid=301)
            assert "синтетика" in env.last_text().lower()

            # 3. Open data CSV export via m:csv suppresses small cells (n < 10)
            await env.click("m:csv", uid=301)
            assert len(env.documents()) == 1
            fname, raw, _ = env.documents()[-1]
            assert fname == "fraudradar_aggregates.csv"
            rows = list(csv.DictReader(io.StringIO(raw.decode())))
            assert all(int(r["reports"]) >= 10 for r in rows)
    asyncio.run(go())


def test_bot_login_rate_limit_ttl_and_one_time_link(tmp_path):
    async def go():
        async with bot_env(tmp_path) as env:
            await add_user("analyst_sec")

            # 1. 5 failed attempts -> 6th is rate-limited
            for i in range(5):
                await env.send("/login", uid=401, lang="ru")
                before = len(env.session.calls)
                await env.send(f"analyst_sec wrong-{i}", uid=401, lang="ru")
                assert "Неверный логин или пароль" in env.last_text()
                assert any(type(c).__name__ == "DeleteMessage" for c in env.session.calls[before:])
            await env.send("/login", uid=401, lang="ru")
            await env.send(f"analyst_sec {PW}", uid=401, lang="ru")
            assert "Слишком много попыток" in env.last_text()
            assert handlers.auth(401) is None

            # 2. One-time login link works once and fails on reuse or expiry
            token = await state.repo.create_login_link("analyst_sec", ttl=600)
            await env.send(f"/start link_{token}", uid=402, lang="ru")
            assert "analyst_sec" in env.last_text() and handlers.auth(402) is not None

            await env.click("a:logout", uid=402, lang="ru")
            assert handlers.auth(402) is None
            await env.send(f"/start link_{token}", uid=402, lang="ru")
            assert "Ссылка для входа недействительна" in env.last_text()
            assert handlers.auth(402) is None

            expired = await state.repo.create_login_link("analyst_sec", ttl=-10)
            await env.send(f"/start link_{expired}", uid=402, lang="ru")
            assert "Ссылка для входа недействительна" in env.last_text()
            assert handlers.auth(402) is None

            # 3. Session TTL expiry logs the analyst out
            token2 = await state.repo.create_login_link("analyst_sec", ttl=600)
            await env.send(f"/start link_{token2}", uid=403, lang="ru")
            assert handlers.auth(403) is not None
            handlers.AUTH[403]["ts"] = time.time() - handlers.AUTH_TTL - 10
            assert handlers.auth(403) is None
            await env.click("m:queue", uid=403, lang="ru")
            assert "Нужен вход аналитика" in env.last_text()
    asyncio.run(go())

"""Bot handlers end to end with a fake Telegram session (no network)."""
import asyncio
from datetime import datetime

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app.bot import handlers
from app.state import state


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        name = type(method).__name__
        if name in ("SendMessage", "EditMessageText"):
            return Message(message_id=100 + len(self.calls), date=datetime.now(), chat=Chat(id=7, type="private"),
                           text=getattr(method, "text", "")).as_(bot)
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""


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
        dp = Dispatcher()
        dp.include_router(handlers.router)
        handlers.STATE, handlers.BOT, handlers.DP = state, bot, dp
        user = User(id=7, is_bot=False, first_name="Test", language_code="uz")
        chat = Chat(id=7, type="private")
        msg = Message(message_id=1, date=datetime.now(), chat=chat, from_user=user,
                      text="Hurmatli mijoz! Kartangiz bloklandi. SMS kodni ayting https://payme-uz.click").as_(bot)
        await dp.feed_update(bot, Update(update_id=1, message=msg))
        texts = [getattr(c, "text", "") or "" for c in session.calls]
        assert any("Tekshirilmoqda" in t or "Tekshir" in t or "…" in t for t in texts)
        assert any("C" in t and "darajasi" in t for t in texts), texts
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

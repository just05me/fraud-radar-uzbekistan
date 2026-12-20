"""Warnings (decision 9.1 / 15.12): auto only for explicit threats, otherwise analyst queue; recall."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

TASHKENT = timezone(timedelta(hours=5))

from app.analysis import extract
from app.config import settings
from app.core.texts import t

log = logging.getLogger("warnings")
_NUMBERS = re.compile(r"\+?\d[\d\s\-()]{7,}\d")


def sanitize(text: str, limit: int) -> str:
    """Card and phone numbers never reach a warning."""
    return _NUMBERS.sub("***", text or "").strip()[:limit]


class Warnings:
    def __init__(self, repo, engine, sender=None) -> None:
        self.repo, self.engine = repo, engine
        self.sender = sender  # async (chat_id, text) -> 'ok' | 'forbidden' | 'error'
        c = lambda k, d: settings.c("warning", k, d)  # noqa: E731
        self.auto_share = float(c("auto_share_c", 0.70))
        self.auto_rep = int(c("auto_reporters", 10))
        self.cooldown = int(c("cooldown_hours", 24)) * 3600
        self.rate = float(c("rate_per_sec", 20))
        self.limit = int(c("max_chars", 600))
        self.enabled = True

    def decide(self, c: dict) -> str:
        """Auto only on real citizens: synthetic, dataset and channel signals never send a warning by themselves."""
        people = self.engine.citizen_reporters(c.get("root"))
        auto = bool(c.get("malicious")) and (c.get("share_c") or 0) >= self.auto_share and people >= self.auto_rep
        return "auto" if auto else "queue"

    async def evaluate(self, cid: int) -> str | None:
        if not self.enabled:
            return None
        c = self.engine.cstats.get(cid)
        if not c or c.get("verdict") == "false" or c.get("status") == "quiet":
            return None
        last = await self.repo.last_warning(cid)
        if last:
            if last["state"] == "queued":
                # a queued warning becomes automatic once the conditions are met
                if last["mode"] == "analyst" and self.decide(c) == "auto":
                    await self.repo.update_warning(last["id"], mode="auto")
                    await self.send(last["id"], "system")
                    return "auto"
                return None
            recent = (last["sent_at"] or last["created_at"] or 0) > time.time() - self.cooldown
            if recent or c.get("status") != "resumed":
                return None
        mode = self.decide(c)
        ru, uz, gen = await self.compose(cid)
        wid = await self.repo.create_warning(cid, ru, uz, "auto" if mode == "auto" else "analyst", "queued", "system", gen)
        await self.repo.update_campaign(cid, warning_state="queued")
        c["warning_state"] = "queued"
        await self.repo.log("system", "warning_" + mode, "warning", wid, {"campaign": cid})
        if mode == "auto":
            await self.send(wid, "system")
        return mode

    async def compose(self, cid: int) -> tuple[str, str, str]:
        c = self.engine.cstats[cid]
        sigs = await self.repo.campaign_signals(cid, limit=12)
        examples = [sanitize(s["text_masked"] or "", 220) for s in sigs if s["text_masked"]][:3]
        domains = [r["value"] for r in await self.repo.campaign_indicators(cid) if r["type"] == "domain"][:3]
        scheme = c.get("scheme") or "other"
        card = {"scheme_ru": t("ru", "scheme", scheme), "scheme_uz": t("uz", "scheme", scheme), "examples": examples,
                "domains": domains, "reports": c.get("reporter_count"), "advice_ru": t("ru", "advice", scheme)}
        try:
            if not extract.available():
                raise extract.ExtractUnavailable("no_key")
            d = await extract.draft_warning(card, self.limit)
            ru, uz, gen = d["ru"], d["uz"], "gemini"
            if not ru or not uz:
                raise extract.ExtractUnavailable("empty")
        except (extract.ExtractUnavailable, ValueError, KeyError):
            ex = (examples[0][:140] + "…") if examples else (", ".join(domains) or "-")
            ru = t("ru", "warning", "template", scheme=t("ru", "scheme", scheme), example=ex, advice=t("ru", "advice", scheme))
            uz = t("uz", "warning", "template", scheme=t("uz", "scheme", scheme), example=ex, advice=t("uz", "advice", scheme))
            gen = "template"
        return sanitize(ru, self.limit), sanitize(uz, self.limit), gen

    async def _broadcast(self, rows, text_by_lang: dict) -> list[tuple[int, str]]:
        done: list[tuple[int, str]] = []
        for chat_id, lang in rows:
            if not self.sender:
                break
            res = await self.sender(chat_id, text_by_lang.get(lang or "ru") or text_by_lang["ru"])
            if res == "ok":
                done.append((chat_id, lang))
            elif res == "forbidden":
                await self.repo.unsubscribe_chat(chat_id)
            await asyncio.sleep(1.0 / self.rate)
        return done

    async def send(self, wid: int, actor: str, text_ru: str | None = None, text_uz: str | None = None) -> int:
        w = await self.repo.get_warning(wid)
        if not w or w["state"] not in ("queued",):
            return 0
        ru = sanitize(text_ru or w["text_ru"], self.limit)
        uz = sanitize(text_uz or w["text_uz"], self.limit)
        header_ru, header_uz = t("ru", "warning", "header"), t("uz", "warning", "header")
        subs = [(r["chat_id"], r["lang"]) for r in await self.repo.subscribers()]
        sent = await self._broadcast(subs, {"ru": f"{header_ru}\n\n{ru}", "uz": f"{header_uz}\n\n{uz}"})
        await self.repo.add_recipients(wid, sent)
        await self.repo.update_warning(wid, state="sent", sent_at=int(time.time()), recipients=len(sent), text_ru=ru, text_uz=uz, actor=actor)
        await self.repo.update_campaign(w["campaign_id"], warning_state="sent")
        if w["campaign_id"] in self.engine.cstats:
            self.engine.cstats[w["campaign_id"]]["warning_state"] = "sent"
        await self.repo.log(actor, "warning_sent", "warning", wid, {"recipients": len(sent), "subscribers": len(subs)})
        return len(sent)

    async def reject(self, wid: int, actor: str) -> None:
        w = await self.repo.get_warning(wid)
        if w and w["state"] == "queued":
            await self.repo.update_warning(wid, state="rejected", actor=actor)
            await self.repo.update_campaign(w["campaign_id"], warning_state="rejected")
            if w["campaign_id"] in self.engine.cstats:
                self.engine.cstats[w["campaign_id"]]["warning_state"] = "rejected"
            await self.repo.log(actor, "warning_rejected", "warning", wid, {})

    async def recall(self, wid: int, actor: str) -> int:
        w = await self.repo.get_warning(wid)
        if not w or w["state"] != "sent":
            return 0
        c = self.engine.cstats.get(w["campaign_id"], {})
        date = datetime.fromtimestamp(w["sent_at"] or time.time(), TASHKENT).strftime("%d.%m.%Y")
        scheme = c.get("scheme") or "other"
        texts = {"ru": t("ru", "warning", "recall", date=date, scheme=t("ru", "scheme", scheme)),
                 "uz": t("uz", "warning", "recall", date=date, scheme=t("uz", "scheme", scheme))}
        rows = [(r["chat_id"], r["lang"]) for r in await self.repo.recipients(wid)]
        done = await self._broadcast(rows, texts)
        await self.repo.update_warning(wid, state="recalled", recalled_at=int(time.time()))
        await self.repo.update_campaign(w["campaign_id"], warning_state="recalled")
        if w["campaign_id"] in self.engine.cstats:
            self.engine.cstats[w["campaign_id"]]["warning_state"] = "recalled"
        await self.repo.log(actor, "warning_recalled", "warning", wid, {"recipients": len(done)})
        return len(done)

    async def evaluate_live(self) -> int:
        n = 0
        for cid, c in list(self.engine.cstats.items()):
            if c.get("status") in ("new", "active", "resumed") and await self.evaluate(cid):
                n += 1
        return n


def card_json(c: dict) -> dict:
    return {k: (json.loads(v) if k in ("langs", "sources", "brands") and isinstance(v, str) else v) for k, v in c.items()}

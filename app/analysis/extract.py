"""Gemini over REST (no SDK): text from images and audio, warning drafts. Key goes in a header."""
from __future__ import annotations

import base64
import logging

import httpx
import orjson

from app.config import settings

log = logging.getLogger("gemini")


class ExtractUnavailable(Exception):
    pass


OCR_PROMPT = (
    "Перепиши дословно весь текст с изображения (обычно это скриншот сообщения). Сохрани ссылки, "
    "номера телефонов и карт, @имена, суммы. Ничего не добавляй, не переводи и не комментируй. "
    "Если текста нет - верни пустую строку."
)
ASR_PROMPT = (
    "Распознай речь дословно на языке оригинала (узбекский или русский, возможно смешанно). "
    "Сохрани названные номера, суммы, названия банков, приложений и ссылки. Верни только текст."
)
WARN_PROMPT = (
    "Ты готовишь короткое предупреждение гражданам Узбекистана о мошеннической кампании. "
    "Данные кампании (обезличены): {card}. Напиши два текста: на русском и на узбекском (латиница), "
    "каждый не длиннее {limit} символов, в формате: что происходит / как выглядит / что делать. "
    "Не указывай номера карт и телефонов. Не утверждай того, чего нет в данных. "
    'Ответ строго JSON: {{"ru": "...", "uz": "..."}}'
)

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=30)
    return _client


def available() -> bool:
    return bool(settings.gemini_key)


async def _call(parts: list[dict], timeout: float = 25.0, json_mode: bool = False) -> str:
    if not settings.gemini_key:
        raise ExtractUnavailable("no_key")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
    cfg: dict = {"temperature": 0}
    if json_mode:
        cfg["responseMimeType"] = "application/json"
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
    last = "unknown"
    for _ in range(2):  # one retry
        try:
            r = await client().post(url, json=body, headers={"x-goog-api-key": settings.gemini_key}, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                out = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                return "".join(p.get("text", "") for p in out if not p.get("thought")).strip()
            last = f"http_{r.status_code}"
            if r.status_code in (400, 401, 403, 404):
                break
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            last = type(e).__name__
    log.warning("gemini unavailable: %s", last)
    raise ExtractUnavailable(last)


async def from_image(data: bytes, mime: str | None) -> str:
    b64 = base64.b64encode(data).decode()
    return await _call([{"text": OCR_PROMPT}, {"inline_data": {"mime_type": mime or "image/jpeg", "data": b64}}])


async def from_audio(data: bytes, mime: str | None) -> str:
    b64 = base64.b64encode(data).decode()
    return await _call([{"text": ASR_PROMPT}, {"inline_data": {"mime_type": mime or "audio/ogg", "data": b64}}], timeout=25.0)


async def draft_warning(card: dict, limit: int = 600) -> dict:
    prompt = WARN_PROMPT.format(card=orjson.dumps(card).decode(), limit=limit)
    raw = await _call([{"text": prompt}], timeout=25.0, json_mode=True)
    data = orjson.loads(raw)
    return {"ru": str(data.get("ru", ""))[:limit], "uz": str(data.get("uz", ""))[:limit]}

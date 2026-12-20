"""Gemini over REST (no SDK): text from images and audio, warning drafts. Key goes in a header."""
from __future__ import annotations

import base64
import logging
import time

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


# Google retires models (gemini-2.5-flash answers 404 to new keys since late 2026) and flash models get 503 under load:
# the configured model goes first, then these, and a model that answered 404 is never asked again.
FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.8-flash", "gemini-flash-latest")
_dead: set[str] = set()
_good: str | None = None


def _models() -> list[str]:
    order = [_good, settings.gemini_model, *FALLBACK_MODELS]
    out: list[str] = []
    for m in order:
        if m and m not in out and m not in _dead:
            out.append(m)
    return out


async def _call(parts: list[dict], timeout: float = 25.0, json_mode: bool = False) -> str:
    global _good
    if not settings.gemini_key:
        raise ExtractUnavailable("no_key")
    cfg: dict = {"temperature": 0}
    if json_mode:
        cfg["responseMimeType"] = "application/json"
    body = {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
    deadline = time.monotonic() + timeout * 1.8  # the citizen waits: never chain models past this
    last = "unknown"
    for model in _models():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            r = await client().post(url, json=body, headers={"x-goog-api-key": settings.gemini_key},
                                    timeout=min(timeout, remaining))
        except httpx.HTTPError as e:
            last = f"{model}:{type(e).__name__}"
            continue
        if r.status_code == 200:
            try:
                out = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in out if not p.get("thought")).strip()
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                last = f"{model}:{type(e).__name__}"
                continue
            if _good != model:
                log.info("gemini model in use: %s", model)
                _good = model
            return text
        last = f"{model}:http_{r.status_code}"
        if r.status_code == 404:
            _dead.add(model)  # retired or unknown for this key
            if _good == model:
                _good = None
        elif r.status_code in (401, 403):
            break  # the key itself is refused: another model will not help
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
    try:
        data = orjson.loads(raw)
    except ValueError as e:
        raise ExtractUnavailable("bad_json") from e
    if not isinstance(data, dict):
        raise ExtractUnavailable("bad_json")
    ru, uz = data.get("ru"), data.get("uz")
    if not isinstance(ru, str) or not isinstance(uz, str):
        raise ExtractUnavailable("bad_json")
    return {"ru": ru[:limit], "uz": uz[:limit]}

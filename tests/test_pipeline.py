"""Text pipeline: languages, transliteration, indicators, masking, links, APK (tz-dev 16.2)."""
import io
import zipfile

from app.analysis import apk, links
from app.analysis.service import Analyzer
from app.analysis.similar import VectorStore
from app.pipeline import indicators, lang, masking
from app.pipeline.translit import cyr_to_lat, normalize
from ml.synth import luhn_card


def test_uz_cyrillic_and_latin_normalize_to_same_text():
    cyr = "Картангиз блокланди, SMS кодни айтинг"
    lat = "Kartangiz bloklandi, SMS kodni ayting"
    assert lang.detect(cyr) == "uz_cyr"
    assert lang.detect(lat) == "uz_lat"
    assert normalize(cyr, "uz_cyr") == normalize(lat, "uz_lat")
    assert cyr_to_lat("Ўзбекистон ғалаба шошилинч") == "O'zbekiston g'alaba shoshilinch"


def test_new_alphabet_letters_are_mapped():
    assert normalize("qarşi kuraşiş Özbekiston", "uz_lat") == "qarshi kurashish o'zbekiston"


def test_russian_and_mixed():
    assert lang.detect("Здравствуйте, ваша карта заблокирована, назовите код из СМС") == "ru"
    assert lang.detect("Здравствуйте, kartangiz bloklandi, назовите код SMS kodni ayting") == "mixed"


def test_reporter_card_masked_scammer_card_kept():
    rep = luhn_card(__import__("random").Random(1))
    scam = luhn_card(__import__("random").Random(2))
    text = f"Мне написали: переведите предоплату на карту {scam}. Моя карта {rep}, меня зовут Азиз"
    inds = indicators.extract(text, "citizen")
    cards = {i.value: i.owner for i in inds if i.type == "card"}
    assert cards[scam.replace(" ", "")] == "scammer"
    assert cards[rep.replace(" ", "")] == "reporter"
    masked = masking.apply(text, inds)
    assert scam in masked or scam.replace(" ", "") in masked
    assert rep not in masked and rep.replace(" ", "") not in masked
    assert "Азиз" not in masked


def test_cyrillic_e_in_payme_is_lookalike():
    info = links.analyze("https://paymе.uz/login")  # Cyrillic "е"
    assert not info.official
    assert info.mixed_script or info.lookalike


def test_punycode_domain_flagged():
    info = links.analyze("https://xn--pyme-9ve.uz")
    assert info.punycode
    assert not info.official


def test_official_domain_is_official():
    info = links.analyze("https://payme.uz")
    assert info.official and not info.lookalike


def test_bare_link_is_url_type_and_scored():
    a = Analyzer(VectorStore(384), None)
    res = a.analyze_text("https://payme-uz.click/kirish")
    assert res.raw_type == "url"
    assert res.status == "ok"
    assert res.level in ("B", "C")


def test_hello_is_insufficient():
    a = Analyzer(VectorStore(384), None)
    res = a.analyze_text("привет")
    assert res.status == "insufficient" and res.level == "N"


def test_apk_with_read_sms_is_dangerous():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("AndroidManifest.xml", "manifest android.permission.READ_SMS android.permission.INTERNET")
        z.writestr("classes.dex", b"dex\n035")
    data = buf.getvalue()
    assert apk.is_apk(data)
    info = apk.analyze(data)
    assert "READ_SMS" in info["dangerous"]
    a = Analyzer(VectorStore(384), None)
    res = a.analyze_text("", raw_type="apk", apk_info=info)
    assert res.level == "C"


def test_scheme_rules_for_loan_from_hijacked_account_and_blocked_card():
    from app.analysis.service import Analyzer
    from app.analysis.similar import VectorStore

    a = Analyzer(VectorStore(384), None)
    loans = [
        "Привет! Займи срочно 50000 рублей, завтра верну, очень срочно! Не звони только",
        "Salom! Qarz berib yuboring, ertaga qaytaraman, juda shoshilinch, qo'ng'iroq qilmang",
        "Салом! Қарз бериб юборинг, эртага қайтараман, жуда шошилинч, қўнғироқ қилманг",
    ]
    for text in loans:
        r = a.analyze_text(text)
        assert r.level in ("B", "C") and r.scheme == "tg_takeover", (text, r.level, r.scheme)

    blocked = [
        "Hurmatli mijoz! Kartangiz bloklandi. Blokdan chiqarish uchun SMS kodni ayting: https://payme-uz.click",
        "Уважаемый клиент! Ваша карта заблокирована. Чтобы разблокировать, назовите код из СМС: https://payme-uz.click",
        "Ҳурматли мижоз! Картангиз блокланди. Блокдан чиқариш учун SMS кодни айтинг: https://payme-uz.click",
    ]
    for text in blocked:
        r = a.analyze_text(text)
        assert r.level in ("B", "C") and r.scheme == "bank_call", (text, r.level, r.scheme)

    for text in ("Мама, верну долг в пятницу, как договаривались, целую",
                 "Одолжи мне 100 тысяч до зарплаты, пожалуйста"):
        r = a.analyze_text(text)
        assert r.level == "A" and r.scheme == "not_fraud", (text, r.level, r.scheme)

    # the rules must not relabel already recognised APK, trading and prepayment scams
    protected = [
        ("Карта заблокирована? Скачайте приложение и введите SMS код: https://click-uz.top/app.apk", "malware_apk"),
        ("Займитесь инвестициями и получайте 5% в день, гарантированная прибыль, пишите @invest_pro_uz", "trading"),
        ("Инвестиции в криптовалюту: верну через месяц 40% дохода, без риска, пишите @invest_pro_uz", "trading"),
        ("Продавец просит предоплату 500000 сум, обещает доставку завтра, если не придет - верну сегодня",
         "prepayment"),
    ]
    for text, scheme in protected:
        r = a.analyze_text(text)
        assert r.level in ("B", "C") and r.scheme == scheme, (text, r.level, r.scheme)


def test_gemini_skips_a_retired_model(monkeypatch):
    import asyncio
    from app.analysis import extract
    from app.config import settings

    calls = []

    class Resp:
        def __init__(self, code, text=""):
            self.status_code, self._text = code, text

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}

    class FakeClient:
        async def post(self, url, **kw):
            model = url.split("/models/")[1].split(":")[0]
            calls.append(model)
            return Resp(404) if model == "gemini-2.5-flash" else Resp(200, "текст со скриншота")

    monkeypatch.setattr(settings, "gemini_key", "test-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-2.5-flash")
    monkeypatch.setattr(extract, "client", lambda: FakeClient())
    monkeypatch.setattr(extract, "_dead", set())
    monkeypatch.setattr(extract, "_good", None)
    assert asyncio.run(extract._call([{"text": "x"}])) == "текст со скриншота"
    assert calls == ["gemini-2.5-flash", "gemini-3.5-flash-lite"]
    calls.clear()
    asyncio.run(extract._call([{"text": "x"}]))
    assert calls == ["gemini-3.5-flash-lite"]  # the retired model is not asked again


def test_gemini_falls_back_on_timeout_429_and_5xx(monkeypatch):
    import asyncio
    import httpx
    from app.analysis import extract
    from app.config import settings

    calls = []

    class Resp:
        def __init__(self, code, text=""):
            self.status_code, self._text = code, text

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}

    class FakeClient:
        async def post(self, url, **kw):
            model = url.split("/models/")[1].split(":")[0]
            calls.append((model, kw["timeout"]))
            if len(calls) == 1:
                raise httpx.ReadTimeout("slow")
            if len(calls) == 2:
                return Resp(429)
            if len(calls) == 3:
                return Resp(503)
            return Resp(200, "готово")

    monkeypatch.setattr(settings, "gemini_key", "test-key")
    monkeypatch.setattr(settings, "gemini_model", "test-model")
    monkeypatch.setattr(extract, "client", lambda: FakeClient())
    monkeypatch.setattr(extract, "_dead", set())
    monkeypatch.setattr(extract, "_good", None)
    assert asyncio.run(extract._call([{"text": "x"}])) == "готово"
    assert [m for m, _ in calls] == [
        "test-model", "gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.8-flash"]
    assert all(0 < t <= 25 for _, t in calls)
    assert extract._good == "gemini-3.8-flash" and extract._dead == set()


def test_gemini_total_deadline_stops_falling_further(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import httpx
    import pytest
    from app.analysis import extract
    from app.config import settings

    now = [0.0]
    calls = []

    class FakeClient:
        async def post(self, url, **kw):
            model = url.split("/models/")[1].split(":")[0]
            calls.append((model, kw["timeout"]))
            now[0] += 15.0
            raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(settings, "gemini_key", "test-key")
    monkeypatch.setattr(settings, "gemini_model", "test-model")
    monkeypatch.setattr(extract, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(extract, "client", lambda: FakeClient())
    monkeypatch.setattr(extract, "_dead", set())
    monkeypatch.setattr(extract, "_good", None)
    with pytest.raises(extract.ExtractUnavailable):
        asyncio.run(extract._call([{"text": "x"}], timeout=25.0))
    assert [m for m, _ in calls] == [
        "test-model", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]
    assert [round(t, 3) for _, t in calls] == [25.0, 25.0, 15.0]
    assert now[0] == 45.0


def test_gemini_stops_on_auth_error(monkeypatch):
    import asyncio
    import pytest
    from app.analysis import extract
    from app.config import settings

    calls = []

    class Resp:
        def __init__(self, code):
            self.status_code = code

    for code in (401, 403):
        class FakeClient:
            async def post(self, url, **kw):
                calls.append(url.split("/models/")[1].split(":")[0])
                return Resp(code)

        calls.clear()
        monkeypatch.setattr(settings, "gemini_key", "test-key")
        monkeypatch.setattr(settings, "gemini_model", "test-model")
        monkeypatch.setattr(extract, "client", lambda: FakeClient())
        monkeypatch.setattr(extract, "_dead", set())
        monkeypatch.setattr(extract, "_good", None)
        with pytest.raises(extract.ExtractUnavailable) as err:
            asyncio.run(extract._call([{"text": "x"}]))
        assert calls == ["test-model"]
        assert f"http_{code}" in str(err.value)


def test_gemini_draft_warning_uses_json_mode_and_survives_404(monkeypatch):
    import asyncio
    import json
    import pytest
    from app.analysis import extract
    from app.config import settings

    calls, bodies = [], []
    payload = json.dumps({"ru": "R" * 20, "uz": "U" * 20})

    class Resp:
        def __init__(self, code, text=""):
            self.status_code, self._text = code, text

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": self._text}]}}]}

    class FakeClient:
        async def post(self, url, **kw):
            model = url.split("/models/")[1].split(":")[0]
            calls.append(model)
            bodies.append(kw["json"])
            if model == "retired":
                return Resp(404)
            return Resp(200, payload)

    monkeypatch.setattr(settings, "gemini_key", "test-key")
    monkeypatch.setattr(settings, "gemini_model", "retired")
    monkeypatch.setattr(extract, "client", lambda: FakeClient())
    monkeypatch.setattr(extract, "_dead", set())
    monkeypatch.setattr(extract, "_good", None)
    out = asyncio.run(extract.draft_warning({"scheme_ru": "проверка"}, limit=12))
    assert out == {"ru": "R" * 12, "uz": "U" * 12}
    assert calls == ["retired", "gemini-3.5-flash-lite"]
    assert all(b["generationConfig"]["responseMimeType"] == "application/json" for b in bodies)

    class BadClient:
        async def post(self, url, **kw):
            return Resp(200, "not json")

    monkeypatch.setattr(extract, "client", lambda: BadClient())
    with pytest.raises(extract.ExtractUnavailable, match="bad_json"):
        asyncio.run(extract.draft_warning({"scheme_ru": "проверка"}, limit=12))


def test_gemini_key_is_not_logged(monkeypatch, caplog):
    import asyncio
    import logging
    import httpx
    import pytest
    from app.analysis import extract
    from app.config import settings

    secret = "SECRET-GEMINI-KEY-0123456789"
    seen_headers = []

    class FakeClient:
        async def post(self, url, **kw):
            assert secret not in url
            seen_headers.append(kw["headers"]["x-goog-api-key"])
            raise httpx.ConnectError(f"failed with {secret}")

    monkeypatch.setattr(settings, "gemini_key", secret)
    monkeypatch.setattr(settings, "gemini_model", "test-model")
    monkeypatch.setattr(extract, "client", lambda: FakeClient())
    monkeypatch.setattr(extract, "_dead", set())
    monkeypatch.setattr(extract, "_good", None)
    with caplog.at_level(logging.DEBUG, logger="gemini"):
        with pytest.raises(extract.ExtractUnavailable) as err:
            asyncio.run(extract._call([{"text": "x"}]))
    assert seen_headers and all(h == secret for h in seen_headers)
    assert secret not in str(err.value)
    assert secret not in caplog.text

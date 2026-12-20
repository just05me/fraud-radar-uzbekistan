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

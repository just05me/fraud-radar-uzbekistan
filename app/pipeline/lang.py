"""Language: ru / uz_lat / uz_cyr / mixed / other."""
from __future__ import annotations

import re

from app.pipeline.translit import UZ_CYR_LETTERS, unify_apostrophes

_URLISH = re.compile(r"(?:https?://|www\.)\S+|\S+\.[a-z]{2,6}(?:/\S*)?|@\w+", re.I)
_WORD = re.compile(r"[a-zа-яёўқғҳ']+", re.I)

UZ_CYR_WORDS = {
    "ва", "учун", "билан", "сиз", "сизнинг", "сизга", "эмас", "ҳам", "керак", "пул", "рақам",
    "рақами", "хабар", "бизнинг", "ёки", "мумкин", "қилинг", "қилиш", "бўйича", "ҳисоб",
    "ҳисобингиз", "картангиз", "тўлов", "ютуқ", "сўм", "илтимос", "ҳурматли", "мижоз",
    "юборинг", "ўтказинг", "дан", "га", "да", "ни", "нинг", "бу", "шу", "мен", "сизни",
    "бор", "йўқ", "кейин", "ҳозир", "банк", "кодни", "айтинг", "бўлди", "қилди",
}
RU_WORDS = {
    "и", "в", "не", "на", "что", "вы", "ваш", "ваша", "вашей", "вам", "вас", "это", "для", "с",
    "по", "как", "от", "у", "к", "за", "из", "о", "мы", "карта", "карту", "деньги", "срочно",
    "код", "если", "или", "был", "была", "будет", "есть", "уже", "только", "чтобы", "мошенники",
    "сообщение", "банк", "номер", "здравствуйте", "добрый", "день", "ваши",
}
UZ_LAT_WORDS = {
    "va", "uchun", "bilan", "siz", "sizning", "sizga", "emas", "ham", "kerak", "pul", "karta",
    "kartangiz", "raqam", "raqami", "xabar", "bizning", "olish", "berish", "yoki", "mumkin",
    "qiling", "qilish", "bo'yicha", "hisob", "hisobingiz", "to'lov", "yutuq", "so'm", "kod",
    "iltimos", "hurmatli", "mijoz", "yuboring", "o'tkazing", "bu", "shu", "men", "sizni",
    "bor", "yo'q", "keyin", "hozir", "kodni", "ayting", "bo'ldi", "qildi", "uchun", "bank",
    "tabriklaymiz", "yutdingiz", "ma'lumot", "batafsil", "orqali", "havola", "bosing",
}
EN_WORDS = {
    "the", "and", "you", "your", "to", "of", "is", "for", "account", "click", "here",
    "please", "win", "prize", "this", "with", "are", "have", "now", "verify",
}


def detect(text: str) -> str:
    if not text:
        return "other"
    t = unify_apostrophes(_URLISH.sub(" ", text))
    cyr = sum(1 for ch in t if "Ѐ" <= ch <= "ӿ")
    lat = sum(1 for ch in t if "a" <= ch.lower() <= "z")
    if cyr + lat < 3:
        return "other"
    words = [w.lower() for w in _WORD.findall(t)]
    share_cyr = cyr / (cyr + lat)
    if 0.3 < share_cyr < 0.7:
        return "mixed"
    if share_cyr >= 0.7:
        if any(ch in UZ_CYR_LETTERS for ch in t):
            return "uz_cyr"
        uz = sum(w in UZ_CYR_WORDS for w in words)
        ru = sum(w in RU_WORDS for w in words)
        return "uz_cyr" if uz > ru else "ru"
    uz = sum(w in UZ_LAT_WORDS for w in words)
    en = sum(w in EN_WORDS for w in words)
    if uz and uz >= en:
        return "uz_lat"
    if re.search(r"\b\w*(?:o'|g')\w*", t.lower()):
        return "uz_lat"
    return "other"

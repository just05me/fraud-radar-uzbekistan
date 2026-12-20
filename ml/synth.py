"""Synthetic messages (source='synthetic'): templates per scheme in RU, UZ Latin and UZ Cyrillic, legit negatives
and hybrids. Used to train the models and to seed the demo. Every generated row carries source='synthetic'
and is shown with the «синтетика» badge. Templates are an AI draft: the team must review them.

Cards are Luhn-valid but random; phones use real operator codes with random digits; domains are invented
look-alikes on cheap TLDs. Nothing here refers to a real person.
"""
from __future__ import annotations

import random
import re

BRANDS = ["Payme", "Click", "Uzum Bank", "Kapitalbank", "Humo", "Uzcard", "Paynet", "Agrobank", "Hamkorbank", "Anorbank", "NBU", "Davr Bank"]
FAKE_DOMAINS = ["payme-uz.click", "paymee.uz", "click-bonus.site", "uzum-bank.top", "humo-karta.online", "kapitalbank-uz.icu",
                "soliq-qaytarish.site", "my-gov-uz.info", "olx-uz.delivery-pay.top", "uzcard-aksiya.xyz", "paynet-bonus.shop",
                "agrobank-kredit.online", "telegram-premium.gift", "tg-vote.top", "konkurs-ovoz.site", "uzum-market.sale"]
OFFICIAL = ["payme.uz", "click.uz", "uzum.uz", "kapitalbank.uz", "my.gov.uz", "soliq.uz", "olx.uz"]
HANDLES = ["@payme_support_uz", "@uzum_yordam", "@invest_pro_uz", "@crypto_daromad", "@humo_help", "@click_admin_uz", "@kredit_tez"]
APKS = ["Payme_Bonus.apk", "Soliq_Qaytarish.apk", "Rasmlar.apk", "Foto_2026.apk", "Uzum_Yangilash.apk", "Pochta_Trek.apk", "Video_Tabrik.apk"]
AMOUNTS = ["500 000", "1 200 000", "3 000 000", "150 000", "2 500 000", "750 000", "10 000 000"]
NAMES_UZ = ["Dilshod", "Nodira", "Sardor", "Gulnora", "Jasur", "Malika"]

T: dict[str, dict[str, list[str]]] = {
    "malware_apk": {
        "ru": ["Привет, это ты на фото? Посмотри {apk}", "Ваша посылка задержана на таможне. Установите приложение для отслеживания: {apk}",
               "{brand}: обновите приложение, иначе карта будет заблокирована. Скачайте {apk}", "Это видео с тобой, срочно открой {apk}",
               "Налоговая возвращает вам {amount} сум. Установите приложение и подтвердите: {apk}"],
        "uz": ["Salom, bu sizning rasmlaringizmi? Ko'ring {apk}", "Posilkangiz bojxonada ushlab qolindi. Kuzatish uchun ilovani o'rnating: {apk}",
               "{brand}: ilovani yangilang, aks holda kartangiz bloklanadi. Yuklab oling {apk}", "Bu videoda sen borsan, tezda och {apk}",
               "Soliq idorasi sizga {amount} so'm qaytaradi. Ilovani o'rnatib tasdiqlang: {apk}"],
    },
    "tg_takeover": {
        "ru": ["Привет! Проголосуй, пожалуйста, за мою племянницу в конкурсе, очень надо: https://{fake}/vote",
               "Вам подарен Telegram Premium на 12 месяцев! Активируйте до конца дня: https://{fake}",
               "Привет, мне не приходит код, я указал твой номер. Пришли, пожалуйста, код, который тебе пришёл",
               "Ваш аккаунт будет удалён за нарушение правил. Подтвердите владение: https://{fake}/login",
               "Помоги, пожалуйста, нажми на ссылку и войди через телеграм, это для голосования https://{fake}"],
        "uz": ["Salom! Iltimos, jiyanim uchun tanlovda ovoz bering, juda kerak: https://{fake}/vote",
               "Sizga 12 oylik Telegram Premium sovg'a qilindi! Bugun faollashtiring: https://{fake}",
               "Salom, menga kod kelmayapti, sening raqamingni yozib qo'ydim. Senga kelgan kodni yuborib yubor",
               "Akkauntingiz qoidabuzarlik uchun o'chiriladi. Tasdiqlash uchun kiring: https://{fake}/login",
               "Iltimos, havolaga kirib telegram orqali ovoz berib yuboring https://{fake}"],
    },
    "prepayment": {
        "ru": ["Здравствуйте, товар ещё продаётся? Я оплатил через безопасную сделку OLX, чтобы получить деньги, введите данные карты: https://{fake}",
               "iPhone 15 Pro за 4 500 000 сум, отправлю почтой после предоплаты 50% на карту {card}",
               "Сдаю квартиру недорого, чтобы забронировать переведите предоплату {amount} сум на карту {card}",
               "Покупатель оплатил заказ. Для получения средств подтвердите карту по ссылке https://{fake}",
               "Продаю авто срочно, нужна предоплата за осмотр {amount} сум, карта {card}, звоните {phone}"],
        "uz": ["Assalomu alaykum, mahsulotingiz sotiladimi? Pulni OLX xavfsiz bitimi orqali o'tkazdim, olish uchun karta ma'lumotlarini kiriting: https://{fake}",
               "iPhone 15 Pro 4 500 000 so'm, 50% oldindan to'lovdan keyin pochta orqali yuboraman, karta {card}",
               "Arzon kvartira ijaraga, band qilish uchun oldindan to'lov {amount} so'm kartaga {card}",
               "Xaridor buyurtmani to'ladi. Pulni olish uchun kartangizni havola orqali tasdiqlang https://{fake}",
               "Mashina sotiladi shoshilinch, ko'rish uchun oldindan {amount} so'm to'lov, karta {card}, tel {phone}"],
    },
    "trading": {
        "ru": ["Зарабатывай от 300$ в день на криптовалюте! Наш аналитик даёт сигналы, пиши {handle}",
               "Инвестиции с гарантированной доходностью 5% в день. Минимальный депозит 100$. Подробности {handle}",
               "Биржевой робот приносит 40% в месяц, без риска. Регистрация: https://{fake}",
               "Я заработала {amount} сум за неделю на трейдинге, научу бесплатно, пиши {handle}"],
        "uz": ["Kriptovalyutada kuniga 300$ dan ishlang! Tahlilchimiz signal beradi, yozing {handle}",
               "Investitsiya: kuniga 5% kafolatlangan daromad. Minimal depozit 100$. Batafsil {handle}",
               "Birja roboti oyiga 40% foyda keltiradi, xavfsiz. Ro'yxatdan o'ting: https://{fake}",
               "Men treyding orqali bir haftada {amount} so'm ishladim, bepul o'rgataman, yozing {handle}"],
    },
    "pyramid": {
        "ru": ["Приглашай друзей и получай 30% от их вкладов! Вход всего 50$, выплаты каждый день",
               "Новый проект: вложи 100 000 сум, через 10 дней получи 300 000. Приведи двоих - доход удвоится",
               "Клуб взаимопомощи: внёс {amount} сум, получаешь в 3 раза больше, когда придут новые участники"],
        "uz": ["Do'stlaringizni taklif qiling va ularning qo'yilmasidan 30% oling! Kirish atigi 50$, to'lov har kuni",
               "Yangi loyiha: 100 000 so'm qo'ying, 10 kunda 300 000 oling. Ikki kishini olib keling - daromad ikki baravar",
               "O'zaro yordam klubi: {amount} so'm kiritasiz, yangi a'zolar kelganda 3 baravar ko'p olasiz"],
    },
    "bank_call": {
        "ru": ["Здравствуйте, это служба безопасности {brand}. По вашей карте попытка списания {amount} сум. Для отмены назовите код из СМС",
               "Ваша карта {brand} заблокирована из-за подозрительной операции. Срочно позвоните {phone}",
               "Сотрудник {brand}: для защиты средств продиктуйте номер карты и срок действия",
               "{brand}: на ваше имя оформляется кредит. Чтобы отменить, сообщите код подтверждения оператору {phone}",
               "Уважаемый клиент {brand}, ваш счёт будет закрыт. Подтвердите данные карты: https://{fake}"],
        "uz": ["Assalomu alaykum, {brand} xavfsizlik xizmatidan. Kartangizdan {amount} so'm yechishga urinish bo'ldi. Bekor qilish uchun SMS kodni ayting",
               "{brand} kartangiz shubhali operatsiya sababli bloklandi. Zudlik bilan qo'ng'iroq qiling {phone}",
               "{brand} xodimi: mablag'ingizni himoya qilish uchun karta raqami va amal qilish muddatini ayting",
               "{brand}: nomingizga kredit rasmiylashtirilmoqda. Bekor qilish uchun tasdiqlash kodini operatorga ayting {phone}",
               "Hurmatli {brand} mijozi, hisobingiz yopiladi. Karta ma'lumotlarini tasdiqlang: https://{fake}"],
    },
    "online_credit": {
        "ru": ["Вам одобрен кредит 10 000 000 сум без справок! Для получения оплатите страховку {amount} сум на карту {card}",
               "Кредит за 15 минут без поручителей. Нужна только предоплата за оформление {amount} сум, пишите {handle}",
               "Микрозайм одобрен! Чтобы деньги поступили, подтвердите карту по ссылке https://{fake}"],
        "uz": ["Sizga 10 000 000 so'm kredit ma'qullandi, ma'lumotnomasiz! Olish uchun sug'urta {amount} so'm kartaga {card}",
               "15 daqiqada kafilsiz kredit. Faqat rasmiylashtirish uchun {amount} so'm oldindan to'lov, yozing {handle}",
               "Mikroqarz ma'qullandi! Pul tushishi uchun kartangizni havola orqali tasdiqlang https://{fake}"],
    },
    "other": {
        "ru": ["Поздравляем! Вы выиграли iPhone 15 в акции {brand}! Чтобы забрать приз, перейдите https://{fake}",
               "Вы получили выплату от государства {amount} сум. Для получения введите данные карты https://{fake}",
               "Ваш номер выиграл в лотерее {amount} сум. Оплатите комиссию на карту {card}"],
        "uz": ["Tabriklaymiz! Siz {brand} aksiyasida iPhone 15 yutib oldingiz! Sovg'ani olish uchun https://{fake}",
               "Sizga davlatdan {amount} so'm to'lov tayinlandi. Olish uchun karta ma'lumotlarini kiriting https://{fake}",
               "Raqamingiz lotereyada {amount} so'm yutdi. Komissiyani kartaga to'lang {card}"],
    },
}
LEGIT: dict[str, list[str]] = {
    "ru": ["Покупка {amount} сум, Korzinka. Баланс: 1 234 567 сум. {brand}", "Код подтверждения: {code}. Никому не сообщайте его, даже сотрудникам банка.",
           "Привет! Во сколько завтра встречаемся?", "Ваш заказ доставлен в пункт выдачи Uzum Market. Заберите до пятницы.",
           "{brand} напоминает: сотрудники банка никогда не спрашивают код из СМС и данные карты.",
           "Скинь, пожалуйста, фото с праздника", "Оплатить коммунальные услуги можно в приложении: https://{official}",
           "Мама, я задержусь, буду в восемь", "Зачисление {amount} сум на карту. {brand}", "Собрание родителей в пятницу в 18:00, кабинет 12",
           "Перевод {amount} сум выполнен успешно. Спасибо, что пользуетесь {brand}", "Скидки до 30% на технику в эти выходные, подробности на https://{official}"],
    "uz": ["Xarid {amount} so'm, Korzinka. Balans: 1 234 567 so'm. {brand}", "Tasdiqlash kodi: {code}. Uni hech kimga, hatto bank xodimlariga ham aytmang.",
           "Salom, ertaga darsga kelasanmi?", "Buyurtmangiz Uzum Market topshirish punktiga yetkazildi. Jumagacha olib keting.",
           "{brand} eslatadi: bank xodimlari hech qachon SMS kod va karta ma'lumotlarini so'ramaydi.",
           "Bayram rasmlarini tashlab yuborgin", "Kommunal to'lovlarni ilovada to'lash mumkin: https://{official}",
           "Oyi, men kech qolaman, sakkizda boraman", "Kartangizga {amount} so'm tushdi. {brand}", "Ota-onalar yig'ilishi juma kuni soat 18:00 da, 12-xona",
           "{amount} so'm o'tkazma muvaffaqiyatli bajarildi. {brand} dan foydalanganingiz uchun rahmat", "Dam olish kunlari texnikaga 30% gacha chegirma, batafsil https://{official}"],
}

_LAT2CYR = [("sh", "ш"), ("Sh", "Ш"), ("SH", "Ш"), ("ch", "ч"), ("Ch", "Ч"), ("o'", "ў"), ("O'", "Ў"), ("g'", "ғ"), ("G'", "Ғ"),
            ("yo", "ё"), ("Yo", "Ё"), ("yu", "ю"), ("Yu", "Ю"), ("ya", "я"), ("Ya", "Я"), ("ye", "е"), ("Ye", "Е"), ("ng", "нг")]
_SINGLE = dict(zip("abdefghijklmnopqrstuvxyzABDEFGHIJKLMNOPQRSTUVXYZ'", "абдефгҳижклмнопқрстувхйзАБДЕФГҲИЖКЛМНОПҚРСТУВХЙЗъ"))


def lat_to_cyr(text: str) -> str:
    """Rough Uzbek Latin -> Cyrillic for synthetic variety. Links, cards, handles and file names stay Latin."""
    keep = re.findall(r"https?://\S+|@\w+|\S+\.apk|[\d ]{9,}", text)
    for i, k in enumerate(keep):
        text = text.replace(k, f"\x00{i}\x00", 1)
    for a, b in _LAT2CYR:
        text = text.replace(a, b)
    text = "".join(_SINGLE.get(ch, ch) for ch in text)
    for i, k in enumerate(keep):
        text = text.replace(f"\x00{i}\x00", k, 1)
    return text


def luhn_card(rng: random.Random) -> str:
    prefix = rng.choice(["8600", "9860", "5614", "4278"])
    digits = [int(c) for c in prefix] + [rng.randint(0, 9) for _ in range(11)]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    digits.append((10 - total % 10) % 10)
    s = "".join(map(str, digits))
    return " ".join(s[i:i + 4] for i in range(0, 16, 4))


def phone(rng: random.Random) -> str:
    return f"+998 {rng.choice(['90', '91', '93', '94', '97', '99', '33', '88'])} {rng.randint(100, 999)} {rng.randint(10, 99)} {rng.randint(10, 99)}"


def fill(tpl: str, rng: random.Random, fake: str | None = None) -> str:
    return tpl.format(brand=rng.choice(BRANDS), fake=fake or rng.choice(FAKE_DOMAINS), official=rng.choice(OFFICIAL),
                      handle=rng.choice(HANDLES), apk=rng.choice(APKS), amount=rng.choice(AMOUNTS), card=luhn_card(rng),
                      phone=phone(rng), code=rng.randint(100000, 999999), name=rng.choice(NAMES_UZ))


def generate(n_per: int = 40, seed: int = 7) -> list[dict]:
    """Rows: text, lang (ru/uz_lat/uz_cyr), scheme, fraud (0/1), group (template id for an honest split), source='synthetic'."""
    rng = random.Random(seed)
    rows = []
    for scheme, by_lang in T.items():
        for lang, tpls in by_lang.items():
            for ti, tpl in enumerate(tpls):
                for _ in range(max(1, n_per // len(tpls))):
                    text = fill(tpl, rng)
                    variants = [("ru", text)] if lang == "ru" else [("uz_lat", text), ("uz_cyr", lat_to_cyr(text))]
                    for lg, tx in variants:
                        rows.append({"text": tx, "lang": lg, "scheme": scheme, "fraud": 1, "group": f"{scheme}:{lang}:{ti}", "source": "synthetic"})
    for lang, tpls in LEGIT.items():
        for ti, tpl in enumerate(tpls):
            for _ in range(max(1, (n_per * 2) // len(tpls))):
                text = fill(tpl, rng)
                variants = [("ru", text)] if lang == "ru" else [("uz_lat", text), ("uz_cyr", lat_to_cyr(text))]
                for lg, tx in variants:
                    rows.append({"text": tx, "lang": lg, "scheme": "not_fraud", "fraud": 0, "group": f"legit:{lang}:{ti}", "source": "synthetic"})
    # hybrids: scam that cites an official site, and legit text that mentions codes and cards
    for _ in range(n_per):
        rows.append({"text": fill("Служба безопасности {brand} ({official}): срочно назовите код из СМС, иначе карта будет заблокирована", rng),
                     "lang": "ru", "scheme": "bank_call", "fraud": 1, "group": "hybrid:bank_official", "source": "synthetic"})
        rows.append({"text": fill("{brand}: bank xodimlari hech qachon kod so'ramaydi. Karta bloklansa, {official} ilovasidan foydalaning", rng),
                     "lang": "uz_lat", "scheme": "not_fraud", "fraud": 0, "group": "hybrid:legit_warning", "source": "synthetic"})
    rng.shuffle(rows)
    return rows


def demo_campaigns(now: int, seed: int = 11) -> list[dict]:
    """Recent synthetic waves for the demo. A wave reuses one set of scammer details (domain, card, phone, handle, APK),
    as real campaigns do, so its messages join into one campaign."""
    rng = random.Random(seed)
    waves = [("bank_call", "uz", 14, "payme-uz.click", "phone"), ("malware_apk", "uz", 12, None, "apk"),
             ("prepayment", "ru", 9, "olx-uz.delivery-pay.top", "card"), ("tg_takeover", "uz", 11, "konkurs-ovoz.site", "fake"),
             ("online_credit", "ru", 7, None, "card"), ("trading", "uz", 6, None, "handle")]
    rows = []
    for wi, (scheme, lang, n, fake, glue) in enumerate(waves):
        kit = {"card": luhn_card(rng), "apk": rng.choice(APKS), "phone": phone(rng), "handle": rng.choice(HANDLES),
               "fake": fake or rng.choice(FAKE_DOMAINS)}
        start = now - rng.randint(6, 60) * 3600
        tpls = T[scheme][lang]
        for k in range(n):
            tpl = rng.choice(tpls)
            if "{" + glue + "}" not in tpl:
                tpl += {"phone": " Tel: {phone}", "card": " Karta: {card}", "fake": " https://{fake}", "handle": " {handle}", "apk": " {apk}"}[glue]
            text = tpl.format(brand=rng.choice(BRANDS), fake=kit["fake"], official=rng.choice(OFFICIAL), handle=kit["handle"],
                              apk=kit["apk"], amount=rng.choice(AMOUNTS), card=kit["card"], phone=kit["phone"],
                              code=rng.randint(100000, 999999), name=rng.choice(NAMES_UZ))
            lg = "ru" if lang == "ru" else ("uz_cyr" if rng.random() < 0.3 else "uz_lat")
            if lg == "uz_cyr":
                text = lat_to_cyr(text)
            rows.append({"text": text, "scheme": scheme, "lang": lg, "ts": min(now - 60, start + k * rng.randint(900, 5400)),
                         "reporter": f"demo:{wi}:{k}", "wave": wi})
    rows.sort(key=lambda r: r["ts"])
    return rows

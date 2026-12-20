"""Default 9 CB fraud scheme categories and shared check-result presentation helpers."""
from __future__ import annotations

import re

from app.core.texts import t
from app.core.types import AnalysisResult

DEFAULT_SCHEMES: list[dict] = [
    {
        "id": 1,
        "code": "malware_apk",
        "title": "Установка вредоносных программ",
        "summary": "Обман с установкой поддельных приложений и APK-файлов.",
        "description": (
            "Мошенники отправляют сообщения с предложением установить приложение якобы от имени банка, "
            "государственного учреждения или службы доставки. После установки программа может получить доступ "
            "к SMS-кодам, данным устройства и банковским счетам."
        ),
        "signs": [
            "Предлагают скачать приложение по неизвестной ссылке.",
            "Просят установить APK-файл вне официального магазина.",
            "Торопят с установкой, угрожая блокировкой счёта или штрафом.",
            "Требуют предоставить расширенные права доступа к устройству.",
        ],
        "advice": [
            "Скачивайте приложения только из официальных магазинов (Google Play, App Store).",
            "Не устанавливайте APK-файлы из чатов, мессенджеров и по ссылкам из SMS.",
            "Не предоставляйте удалённый доступ к телефону незнакомым людям.",
            "При сомнениях связывайтесь с организацией через официальный канал.",
        ],
    },
    {
        "id": 2,
        "code": "bank_call",
        "title": "Выполнение указаний по телефону",
        "summary": "Звонки и сообщения от имени банков, госорганов и служб безопасности.",
        "description": (
            "Злоумышленники представляются сотрудниками банка, ЦБ, МВД или платёжного сервиса. "
            "Под предлогом защиты счёта, отмены подозрительной операции или блокировки карты они "
            "выманивают код из SMS, данные карты или уговаривают перевести деньги на «безопасный счёт»."
        ),
        "signs": [
            "Сообщают о внезапной блокировке карты или попытке списания денег.",
            "Просят продиктовать код из SMS, PIN-код или CVV-код карты.",
            "Уговаривают срочно перевести средства на «резервный» или «безопасный» счёт.",
            "Запрещают класть трубку и перезванивать знакомым или в банк.",
        ],
        "advice": [
            "Немедленно прекратите разговор и положите трубку.",
            "Никому не называйте коды из SMS, пароли, PIN и CVV.",
            "Сами позвоните в банк по номеру, указанному на обороте карты.",
            "Не переводите деньги по указке незнакомого звонящего.",
        ],
    },
    {
        "id": 3,
        "code": "tg_takeover",
        "title": "Захват аккаунтов Telegram",
        "summary": "Попытки получить доступ к чужому аккаунту и просьбы «занять денег».",
        "description": (
            "Мошенники присылают ссылку на фальшивое голосование, подарок или вход в Telegram, чтобы "
            "украсть код входа и перехватить аккаунт. Затем от имени владельца они рассылают друзьям "
            "и коллегам просьбы срочно перевести или занять деньги."
        ),
        "signs": [
            "Просьба проголосовать по ссылке или подтвердить аккаунт на стороннем сайте.",
            "Неожиданная просьба от знакомого срочно занять деньги до завтра.",
            "Отказ созвониться («не звони, занят / на совещании»).",
            "Просьба перевести деньги на карту неизвестного третьего лица.",
        ],
        "advice": [
            "Перезвоните человеку по обычному телефону или видеосвязи, прежде чем переводить деньги.",
            "Не переходите по ссылкам для «голосования» и не вводите там код из Telegram.",
            "Включите двухэтапную аутентификацию (облачный пароль) в настройках Telegram.",
            "Проверьте активные сеансы в Telegram и завершите незнакомые устройства.",
        ],
    },
    {
        "id": 4,
        "code": "trading",
        "title": "Мошеннические предложения о трейдинге",
        "summary": "Обещания быстрого заработка на бирже, криптовалюте и «сигналах».",
        "description": (
            "Злоумышленники заманивают в закрытые каналы и на поддельные торговые платформы, обещая "
            "высокую ежедневную прибыль без риска. Сначала на экране рисуют виртуальный доход, а при "
            "попытке вывести средства требуют оплатить «налог», «комиссию» или «верификацию»."
        ),
        "signs": [
            "Обещают гарантированный высокий доход (например, 5-10% в день).",
            "Переписка ведётся только в Telegram с «личным менеджером» или «аналитиком».",
            "Деньги просят переводить на карты физических лиц, а не на счёт брокера.",
            "При выводе средств требуют доплатить комиссию или страховку.",
        ],
        "advice": [
            "Не переводите деньги на личные карты «трейдеров» и незнакомых платформ.",
            "Проверьте лицензию компании на официальном сайте регулятора.",
            "Не оплачивайте дополнительные «налоги» и «комиссии» для вывода средств.",
            "Помните: гарантированной доходности в трейдинге не бывает.",
        ],
    },
    {
        "id": 5,
        "code": "pyramid",
        "title": "Обещание приумножить деньги",
        "summary": "Финансовые пирамиды, «удвоение» вложений и реферальные схемы.",
        "description": (
            "Организаторы предлагают вложить сумму и быстро получить её в разы больше за счёт "
            "привлечения новых участников или «секретной программы». Выплаты первым участникам идут "
            "из взносов новых людей, пока схема не рухнет."
        ),
        "signs": [
            "Обещают удвоить или многократно приумножить деньги за короткий срок.",
            "Доход зависит от привлечения друзей и знакомых.",
            "Отсутствует прозрачный договор, регистрация и реальный продукт.",
            "Используют давление срочностью: «осталось 2 места», «акция только сегодня».",
        ],
        "advice": [
            "Не участвуйте в схемах, где обещают быстрое удвоение или лёгкий пассивный доход.",
            "Не переводите деньги незнакомцам и не привлекайте в такие проекты близких.",
            "Проверяйте юридическую информацию организации до передачи денег.",
        ],
    },
    {
        "id": 6,
        "code": "prepayment",
        "title": "Предоплата при покупках в интернете",
        "summary": "Обман на маркетплейсах, досках объявлений и в интернет-магазинах.",
        "description": (
            "Продавец или покупатель переводит общение в мессенджер, предлагает цену заметно ниже "
            "рыночной и требует предоплату за бронь или доставку. Либо присылает фишинговую ссылку "
            "якобы для «получения оплаты» или «оформления доставки»."
        ),
        "signs": [
            "Слишком низкая цена на популярный товар или срочная продажа.",
            "Просьба перевести предоплату или задаток на карту до получения товара.",
            "Увод общения из официального чата площадки в Telegram или WhatsApp.",
            "Отправка ссылки на поддельную страницу доставки или оплаты.",
        ],
        "advice": [
            "Не переводите предоплату незнакомым продавцам на личную карту.",
            "Общайтесь и оплачивайте только внутри официальной площадки.",
            "Не вводите данные карты и CVV по ссылкам от покупателей или продавцов.",
        ],
    },
    {
        "id": 7,
        "code": "online_credit",
        "title": "Онлайн-кредиты на имя граждан",
        "summary": "Оформление займов без ведома человека с помощью его данных и кодов.",
        "description": (
            "Мошенники под видом банка, госуслуг или выгодного микрозайма собирают фото паспорта, "
            "селфи, данные карты и SMS-коды, после чего дистанционно оформляют онлайн-кредит или "
            "микрозайм на имя пострадавшего."
        ),
        "signs": [
            "Запрос фото паспорта, ПИНФЛ, селфи или банковских реквизитов в чате.",
            "Предложение «одобренного кредита» без проверки через неизвестную ссылку.",
            "Просьба подтвердить личность или отменить чужую заявку кодом из SMS.",
        ],
        "advice": [
            "Никому не отправляйте фото паспорта и коды подтверждения.",
            "Подавайте заявки на кредит только через официальные приложения банков.",
            "При подозрении на утечку данных сразу обратитесь в банк и проверьте кредитную историю.",
        ],
    },
    {
        "id": 8,
        "code": "gaming",
        "title": "Платежи в онлайн-играх",
        "summary": "Обман с продажей игровых аккаунтов, валюты, скинов и донатов.",
        "description": (
            "Злоумышленники предлагают дешёвую игровую валюту, редкие предметы или раскрутку аккаунта. "
            "После перевода денег они исчезают либо просят данные карты родителей и код подтверждения."
        ),
        "signs": [
            "Предлагают игровую валюту или аккаунт намного дешевле официального магазина.",
            "Просят оплатить перевод на карту или номер телефона вне игры.",
            "Выманивают данные банковской карты и код из SMS якобы для «активации бонуса».",
        ],
        "advice": [
            "Покупайте игровые товары только через официальный магазин внутри игры.",
            "Не передавайте данные карты и SMS-коды незнакомым игрокам и посредникам.",
            "Предупредите детей не вводить реквизиты карты на сторонних сайтах.",
        ],
    },
    {
        "id": 9,
        "code": "other",
        "title": "Неустановленный вид мошенничества",
        "summary": "Прочие подозрительные сценарии, не вошедшие в основные категории.",
        "description": (
            "В эту категорию попадают новые или смешанные схемы социальной инженерии: фальшивые "
            "выигрыши, поддельные компенсации, вымогательство или фишинговые рассылки, использующие "
            "несколько приёмов одновременно."
        ),
        "signs": [
            "Сообщение создаёт искусственную срочность или пугает последствиями.",
            "Обещают неожиданный приз, выплату или лёгкий заработок.",
            "Присутствует подозрительная ссылка или просьба перевести деньги.",
        ],
        "advice": [
            "Не спешите выполнять требования из неожиданного сообщения.",
            "Не переходите по сомнительным ссылкам и не переводите деньги незнакомцам.",
            "Перепроверьте информацию через официальный сайт или горячую линию организации.",
        ],
    },
]

SCHEME_ID_BY_CODE: dict[str, int] = {s["code"]: s["id"] for s in DEFAULT_SCHEMES}

_DIGITS = re.compile(r"\d")


def mask_indicator_value(typ: str, val: str) -> str:
    """Mask PII in indicator values before showing to a citizen."""
    s = (val or "").strip()
    if typ == "card":
        digits = _DIGITS.findall(s)
        if len(digits) >= 8:
            return f"{''.join(digits[:4])} **** **** {''.join(digits[-4:])}"
        return "****"
    if typ == "phone":
        digits = _DIGITS.findall(s)
        if len(digits) >= 5:
            return f"+{''.join(digits[:3])} ** *** ** {''.join(digits[-2:])}"
        return "***"
    if len(s) > 64:
        return s[:61] + "..."
    return s


_TYPE_RU = {
    "url": "Ссылка",
    "domain": "Домен",
    "phone": "Телефон",
    "card": "Карта",
    "handle": "Telegram-аккаунт",
    "apk_hash": "APK-файл",
    "brand": "Упомянутый бренд",
}
_TYPE_UZ = {
    "url": "Havola",
    "domain": "Domen",
    "phone": "Telefon",
    "card": "Karta",
    "handle": "Telegram akkaunt",
    "apk_hash": "APK fayl",
    "brand": "Tilga olingan brend",
}


def build_check_details(res: AnalysisResult, lang: str = "ru") -> dict:
    """Build structured, honest check-result fields from an existing AnalysisResult."""
    uz = lang == "uz"
    if res.level == "C":
        status_label = "Yuqori xavf" if uz else "Высокий риск"
    elif res.level == "B":
        status_label = "Shubhali" if uz else "Подозрительно"
    else:
        status_label = (
            "Firibgarlikning aniq belgilari topilmadi"
            if uz
            else "Явных признаков мошенничества не обнаружено"
        )

    has_category = res.level in ("B", "C") and res.scheme in SCHEME_ID_BY_CODE
    scheme_id = SCHEME_ID_BY_CODE.get(res.scheme) if has_category else None
    category_label = (
        t(lang, "scheme", res.scheme)
        if has_category
        else ("Aniqlab bo'lmadi" if uz else "Не удалось определить")
    )

    # Detected signs (only from real analyzer reasons)
    detected_signs = [r.text_uz if uz else r.text_ru for r in res.reasons]

    # Masked indicators (skip reporter-owned and deduplicate)
    seen_ind: set[tuple[str, str]] = set()
    indicators_masked: list[dict] = []
    type_map = _TYPE_UZ if uz else _TYPE_RU
    for ind in res.indicators:
        if ind.owner != "scammer":
            continue
        masked_val = mask_indicator_value(ind.type, ind.value)
        key = (ind.type, masked_val)
        if key in seen_ind:
            continue
        seen_ind.add(key)
        indicators_masked.append({
            "type": ind.type,
            "label": type_map.get(ind.type, ind.type),
            "value": masked_val,
        })

    # Similar reports & related campaigns (never fabricated)
    similar_count = len(res.similar or [])
    campaign_info = None
    if res.campaign_hint and res.campaign_hint.get("reporters", 0) > 1:
        campaign_info = {
            "reporters": res.campaign_hint["reporters"],
            "days": res.campaign_hint["days"],
            "text": t(lang, "ui", "campaign_hint", n=res.campaign_hint["reporters"], days=res.campaign_hint["days"]),
        }

    # Dynamic recommendations based on detected features/indicators + scheme
    recs: list[str] = []
    f = res.features or {}
    ind_types = {i.type for i in res.indicators if i.owner == "scammer"}

    def add_rec(ru_txt: str, uz_txt: str) -> None:
        txt = uz_txt if uz else ru_txt
        if txt not in recs:
            recs.append(txt)

    if f.get("shortener") or f.get("lookalike") or f.get("punycode") or "url" in ind_types or "domain" in ind_types:
        add_rec("Не переходите по ссылке.", "Havolaga kirmang.")
    if f.get("ask_code"):
        add_rec("Никому не сообщайте код из SMS или одноразовый пароль.", "SMS kod yoki bir martalik parolni hech kimga aytmang.")
    if f.get("apk") or f.get("install") or res.apk or "apk_hash" in ind_types:
        add_rec("Не устанавливайте приложение и не давайте доступ к устройству.", "Noma'lum ilovani o'rnatmang va qurilmaga ruxsat bermang.")
    if f.get("transfer") or f.get("card_data") or "card" in ind_types:
        add_rec("Не переводите деньги и не вводите банковские данные до проверки.", "Tekshirmasdan pul o'tkazmang va karta ma'lumotlarini kiritmang.")
    if "handle" in ind_types:
        add_rec("Проверьте личность отправителя другим способом (позвоните напрямую).", "Yuboruvchining shaxsini boshqa usulda tekshiring (to'g'ridan-to'g'ri qo'ng'iroq qiling).")
    if has_category:
        advice_txt = t(lang, "advice", res.scheme)
        if advice_txt and advice_txt not in recs:
            recs.append(advice_txt)
    if not recs:
        add_rec(
            "Перепроверьте сообщение через официальный источник, прежде чем переходить по ссылкам или переводить деньги.",
            "Havolaga kirish yoki pul o'tkazishdan oldin ma'lumotni rasmiy manba orqali tekshiring.",
        )

    disclaimer = (
        "Avtomatik tahlil firibgarlik faktini tasdiqlamaydi va xabar xavfsizligini kafolatlamaydi."
        if uz
        else "Автоматический анализ не является подтверждением факта мошенничества и не гарантирует безопасность сообщения."
    )

    return {
        "status_label": status_label,
        "category_label": category_label,
        "scheme_id": scheme_id,
        "detected_signs": detected_signs,
        "indicators": indicators_masked,
        "similar_count": similar_count,
        "campaign_info": campaign_info,
        "recommendations": recs,
        "disclaimer": disclaimer,
    }

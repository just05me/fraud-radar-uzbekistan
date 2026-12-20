Searched "FraudLens" dataset phishing OR fraud OR sms huggingface OR github OR kaggle
Searched site:huggingface.co/datasets russian spam OR phishing OR fraud OR sms
Searched site:kaggle.com/datasets russian sms spam OR phishing OR fraud
Searched site:huggingface.co/datasets uzbek OR "uz" spam OR text OR classification
Searched UZCERT OR "Центральный банк Узбекистана" OR "ИИВ" OR "Кибербезопасность" мошенники telegram канал ссылки
Searched PhishTank OpenPhish URLhaus downloadable database dump license terms
Searched LaBSE OR "multilingual-e5" OR "bge-m3" uzbek language support
Searched python uzbek cyrillic latin transliteration library pypi OR github
Searched "ruSpamModels/russian-spam-detection" OR "alt-gnome/telegram-spam" license size rows huggingface
Searched "sukhrobnurali/uzbek_spam_dataset" OR "Digitaluz" huggingface license size rows
Searched site:huggingface.co/datasets "FraudLens" OR "fraud-lens" OR "phishing" russian
Searched "telegram-spam-messages-russian" kaggle license size OR rows
Searched "cyber_102" OR "iiv_cyber" OR "cert_cbu" OR "stopfraud" telegram канал узбекистан мошенники
Searched python typosquatting punycode homoglyph library dnstwist confusable_homoglyphs tldextract pypi
Searched "multilingual-e5-small" OR "multilingual-e5-base" OR "bge-m3" model size parameters memory RAM
Searched "sms" OR "мошенники" OR "фишинг" датасет русский github OR huggingface
Searched "DmitryKRX/anti_spam_ru" OR "ealvaradob/phishing-dataset" huggingface license size rows
Searched site:github.com "FraudLens" dataset OR sms OR phishing
Searched "t.me/cyber_102" OR "t.me/cert_cbu" OR "t.me/uzcert" OR "t.me/centralbankuzbekistan"
Searched "uzbek" sms spam OR phishing dataset kaggle OR github OR huggingface
Searched "UzPhishNet" github OR huggingface OR dataset download
Searched "PhishTank" "online-valid" download without registration OR api key 2025 2026
Searched "sukhrobnurali/uzbek_spam_dataset" OR "fitrat" tahrirchi license pypi
Searched "Bektemir96az96/Uzbek_and_Russian_Phishing_dataset" license OR labels OR columns
Searched "urlhaus.abuse.ch/downloads" csv json auth-key

Ниже — проверенные факты по источникам и практические рекомендации под 12-часовой хакатон с требованием **полного офлайн-демо**. Факты из источников отделены от рекомендаций.

---

### A. Таблица датасетов

> **Факт про FraudLens:** Единого стандартизированного датасета SMS/фишинга под названием **FraudLens** на Hugging Face, Kaggle и GitHub не найдено. Под этим именем существуют отдельные open-source проекты (например, [`srujankothuri/FraudLens`](https://github.com/srujankothuri/FraudLens) — детектор транзакционного фрода на базе PaySim/IEEE-CIS/BAF; мультимодальные прототипы для маркетплейсов; агрегаторы threat-intel API).

| Название | Ссылка | Лицензия | Размер | Языки | Разметка | Пригоден (да/нет) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`Bektemir96az96/Uzbek_and_Russian_Phishing_dataset`** | [Hugging Face](https://huggingface.co/datasets/Bektemir96az96/Uzbek_and_Russian_Phishing_dataset) | Не указана в просмотренных метаданных (проверить на странице) | 100 000 записей (по 50 000 RU и UZ) | RU, UZ | Бинарная (`phishing` / `legitimate`), без разметки по 6 схемам | **Да** (как база для бинарного детектора; нужна ручная/слабая доразметка по схемам) |
| **`sukhrobnurali/uzbek_spam_dataset`** | [Hugging Face](https://huggingface.co/datasets/sukhrobnurali/uzbek_spam_dataset) | MIT | ~2 000 записей | UZ | Бинарная (`spam` / `normal`). **Синтетический** (сгенерирован через Google Gemini API) | **Частично** (только для обучения/аугментации; **не использовать** в финальной тестовой метрике) |
| **`ruSpamModels/russian-spam-detection`** | [Hugging Face](https://huggingface.co/datasets/ruSpamModels/russian-spam-detection) | `cc-by-nc-4.0` (некоммерческая); возможен gated-доступ (принятие условий на HF) | ~4.51 млн строк (категория 1M–10M), ~480 MB parquet | RU | Бинарная (`1` спам / `0` не спам), без типов схем | **Да** (для хакатона/R&D как некоммерческого проекта, как источник RU спама и негативов) |
| **`alt-gnome/telegram-spam`** | [Hugging Face](https://huggingface.co/datasets/alt-gnome/telegram-spam) | В метаданных/производных проектах указывается MIT / CC0 (уточнить в карточке) | 21 400+ строк | RU | Бинарная (Telegram-спам / не спам) | **Да** (быстрый и компактный срез для RU) |
| **`DmitryKRX/anti_spam_ru`** | [Hugging Face](https://huggingface.co/datasets/DmitryKRX/anti_spam_ru) | Не указана явно в просмотренных метаданных | ~66 000 строк | RU | Бинарная / спам-фильтрация | **Частично** (требуется проверка лицензии на странице) |
| **`telegram-spam-messages-russian`** | [Kaggle](https://www.kaggle.com/datasets/telegram-spam-messages-russian) | `CC BY-SA 4.0` | 1 CSV-файл (точный размер на странице не зафиксирован) | RU | Сообщения спама из публичных Telegram-групп | **Да** (нужны негативные примеры из другого источника; для скачивания нужен аккаунт Kaggle) |
| **`Digitaluz/uzbek-language-corpus`** | [Hugging Face](https://huggingface.co/datasets/Digitaluz/) | `ODC-By v1.0` (у отдельных источников свои лицензии: CC BY-SA 4.0, MIT) | 5 637 052 документа (~6 млрд слов) | UZ (латиница и кириллица) | Топики/источники (новости, веб, Telegram, право), без разметки фрода | **Частично** (только как пул чистых «нормальных» текстов на UZ латинице/кириллице) |
| **`murodbek/uz-text-classification`** | [Hugging Face](https://huggingface.co/datasets/murodbek/uz-text-classification) | Проверить на странице | 512 000+ новостей | UZ (латиница) | 15 новостных категорий, без фрода | **Нет** (только для негативных примеров «не фрод») |
| **`ealvaradob/phishing-dataset`** | [Hugging Face](https://huggingface.co/datasets/ealvaradob/phishing-dataset) | `Apache-2.0` | ~20 137 записей (~1.7 GB) | EN | Бинарная (phishing / legitimate) | **Нет** (только как архитектурный референс; язык EN) |

**Ключевой вывод (факт):** Ни один из найденных открытых датасетов **не содержит готовой разметки по вашим 6 схемам** (*вредоносный APK, угон Telegram, предоплата без товара, фейковый трейдинг, пирамида, банковский фишинг*).

---

### B. Источники реальных примеров на RU/UZ

**Факты (публичные официальные источники предупреждений и примеров схем):**
1. **Департамент кибербезопасности МВД РУз (IIV Kiberxavfsizlik markazi):**
   - Telegram-канал: `https://t.me/cyber_102` (публикации о новых схемах мошенничества, фейковых APK и предупреждения).
2. **Центр кибербезопасности ЦБ РУз (CERT-CBU):**
   - Сайт: [cert.cbu.uz](https://cert.cbu.uz) и [cbu.uz](https://cbu.uz)
   - Telegram-канал: `https://t.me/cert_cbu` (разборы фишинговых сайтов, поддельных приложений и краж с карт).
3. **UZCERT (Служба реагирования на киберинциденты):**
   - Сайт: [uzcert.uz](https://uzcert.uz), Telegram-канал: `https://t.me/uzcert`.
4. **Деловые и новостные медиа РУз с регулярными разборами схем и цитатами сообщений:**
   - [spot.uz](https://spot.uz), [podrobno.uz](https://podrobno.uz), [yuz.uz](https://yuz.uz), [advice.uz](https://advice.uz).

**Рекомендация по легальности и сбору за 12 часов:**
- Собирать **только публичные посты с предупреждениями и новостные разборы**, где уже приведены обезличенные формулировки мошенников (без персональных данных жертв, номеров карт реальных людей и закрытых чатов).
- Сделать золотой вручную размеченный набор (хотя бы **150–300 реальных примеров** из этих каналов по 6 схемам + чистые сообщения от банков/маркетплейсов). Это реалистично сделать за 2–3 часа силами команды, и именно этот набор даст честную валидацию и эталоны (anchor-шаблоны) для классификатора.

---

### C. Рекомендуемый стек (офлайн на ноутбуке, 12 часов)

#### 1. Модель эмбеддингов
* **Факты:**
  * [`intfloat/multilingual-e5-small`](https://huggingface.co/intfloat/multilingual-e5-small): ~118M параметров, 384d, 512 токенов, вес ~240 MB (FP16) / ~470 MB (FP32), **~0.5–1 GB RAM**, поддерживает русский и узбекский.
  * [`intfloat/multilingual-e5-base`](https://huggingface.co/intfloat/multilingual-e5-base): ~278M параметров, 768d, 512 токенов, вес ~530 MB (FP16) / ~1.12 GB (FP32), **~1–2 GB RAM**, поддерживает русский и узбекский.
  * [`BAAI/bge-m3`](https://huggingface.co/BAAI/bge-m3): ~569M параметров, 1024d, до 8192 токенов, dense + sparse, вес ~1.1 GB (FP16) / ~2.27 GB (FP32), **~2–4 GB RAM**, поддерживает русский и узбекский.
  * `LaBSE`: более старая модель (2020), 109 языков (включая UZ), 512 токенов, 768d — уступает E5 и BGE-M3 на разговорном тексте.
* **Рекомендация:** Выбирайте **`intfloat/multilingual-e5-small`** (если ноутбук без GPU / 8 GB RAM — быстрый инференс на CPU) или **`intfloat/multilingual-e5-base`** (если есть 16 GB RAM / GPU). `bge-m3` избыточен для коротких SMS/сообщений и медленнее на CPU. Перед демо обязательно заранее скачайте веса локально (`snapshot_download` / `local_files_only=True`).
* **Ограничение:** `multilingual-e5-*` требует префиксов `"query: "` / `"passage: "` и хуже различает редкий узбекский сленг без дообучения или гибрида с ключевыми словами/индикаторами.

#### 2. Транслитерация (UZ кириллица ↔ латиница)
* **Факты:**
  * [`fitrat`](https://pypi.org/project/fitrat/) (от Tahrirchi, лицензия MIT): использует конечные автоматы (`hfst`), корректно обрабатывает сложные контексты (`ц`, `ё/ю/я`, `sh/ch`).
  * [`UzTransliterator`](https://pypi.org/project/UzTransliterator/): поддержка 3 скриптов (кириллица, латиница, Yangi Lotin) с базой исключений.
  * [`uzbek_latin_cyrillic_converter`](https://pypi.org/project/uzbek-latin-cyrillic-converter/): быстрый однопроходный маппинг без тяжёлых зависимостей, но хуже на исключениях.
* **Рекомендация:** Использовать **`fitrat`** (или `UzTransliterator` как запасной, если на конкретной ОС возникнут проблемы со сборкой `hfst` при `pip install fitrat`). Нормализуйте весь узбекский текст в единый скрипт (латиницу) **до** вычисления MinHash и эмбеддингов — иначе одна и та же кампания на кириллице и латинице не склеится.

#### 3. Классификация и объяснение причин (за 12 часов)
* **Рекомендация:**
  * **Двухуровневый гибрид:** (1) Извлечение структурированных индикаторов (URL, домены, `.apk`, `@username`, телефоны `+998...`, 16-значные номера карт) + правила/регулярки под 6 схем; (2) Классификатор поверх эмбеддингов `multilingual-e5-small` (LogisticRegression / LightGBM или k-NN / cosine similarity к эталонным описаниям 6 схем + примерам из золотого набора).
  * **Объяснение причин:** детерминированный конструктор объяснений на основе сработавших факторов: найденные индикаторы (например, «ссылка на `.apk`», «похожий на бренд домен», «упоминание предоплаты/карты») + ближайший похожий шаблон из известной кампании. Это работает мгновенно офлайн и не галлюцинирует (в отличие от локальных LLM).

#### 4. Обнаружение кампаний (склейка сообщений)
* **Сравнение подходов:**
  * *Граф индикаторов (Connected Components / Union-Find)*: 100% точность, если у сообщений общий домен, телефон, карта или `@handle`; но не склеит разные одноразовые домены с одинаковым текстом.
  * *Near-duplicate (MinHash / SimHash)*: отлично ловит шаблонные SMS с подменой суммы/имени, но ломается при перефразировании или смене скрипта (если не делать транслитерацию).
  * *HDBSCAN по эмбеддингам*: ловит перефразированные кампании, но капризен на малом числе сообщений (отправляет редкие сигналы в шум `-1`) и требует подбора `min_cluster_size` / `epsilon`.
* **Рекомендация (что проще и надёжнее за 12 часов):** **Двухэтапная склейка в скользящем окне времени**:
  1. Сначала объединяем по **точным индикаторам** (нормализованный домен, номер телефона, маска карты, `@tg_handle`).
  2. Затем объединяем оставшиеся группы/сообщения, если `cosine_similarity(emb_i, emb_j) >= threshold` (например, `0.85–0.88` — подобрать на валидации) **и** совпадает предполагаемая схема. Кампанией считаем компоненту связности размером $\ge N$ сообщений за окно $\Delta T$. Это проще, стабильнее и предсказуемее HDBSCAN.

#### 5. Проверка ссылок офлайн
* **Факты по дампам и их ограничениям:**
  * **PhishTank:** дампы `online-valid.csv.gz` / `online-valid.json.gz` (`https://phishtank.org/data/online-valid.csv.gz`). Коммерческое использование разрешено условиями Cisco/PhishTank, **но** регистрация новых API-ключей ограничена/закрыта, а анонимное скачивание жёстко лимитируется (возможны блокировки; нужен кастомный `User-Agent`).
  * **OpenPhish:** бесплатный Community Feed — **только для некоммерческого/внутреннего использования**, перераспределение и коммерция запрещены.
  * **URLhaus (abuse.ch):** CSV/JSON-дампы (обновляются каждые 5 мин). Требует бесплатный **`Auth-Key`** (регистрация на `https://auth.abuse.ch/`); бесплатный доступ только по fair use (коммерция — через платный API Spamhaus).
* **Факты по библиотекам для эвристик:**
  * [`tldextract`](https://pypi.org/project/tldextract/) — корректно выделяет домен и суффикс (Public Suffix List; для полного офлайна кэш PSL нужно прогреть до демо).
  * Встроенный модуль `idna` / `.encode('idna')` — проверка punycode (`xn--`).
  * [`confusable-homoglyphs`](https://pypi.org/project/confusable-homoglyphs/) — детектирует смешение скриптов (кириллические `а/о/е/с` в латинском домене).
  * [`dnstwist`](https://pypi.org/project/dnstwist/) или `rapidfuzz` (расстояние Дамерау—Левенштейна) — поиск тайпсквоттинга.
* **Рекомендация:** Заранее (пока есть интернет) скачать один срез URLhaus + OpenPhish/PhishTank (соблюдая некоммерческие условия демо) в локальный SQLite/Bloom-фильтр, а основной упор сделать на **офлайн-эвристики бренда**: `tldextract` + `confusable-homoglyphs` + `idna` + `rapidfuzz` по списку локальных брендов Узбекистана (`uzum`, `payme`, `click`, `tbcbank`, `kapitalbank`, `ipak`, `cbu`, `soliq`, `my.gov.uz`, `olx.uz`, `telegram` и т.д.) + флаг на прямые `.apk`-ссылки и IP-URL.

---

### D. Схема честной оценки

1. **Почему случайный train/test завышает метрики:**
   Мошеннические рассылки шаблонны (меняется только сумма, имя или токен в URL). При случайном разбиении (`random split`) почти идентичные сообщения одной кампании попадают и в `train`, и в `test` — модель просто запоминает шаблоны и показывает F1 ~0.99, проваливаясь на новой кампании с другим текстом.
2. **Правильное разбиение:**
   - **Group Split (`StratifiedGroupKFold`):** группировать по `campaign_id` (или по связным компонентам индикаторов/MinHash-кластерам на неразмеченных данных), чтобы ни один шаблон/домен из `test` не встречался в `train`.
   - **Разделение синтетики:** Если вы генерируете синтетические примеры (или берёте `sukhrobnurali/uzbek_spam_dataset`), держите их **строго только в `train`**. В отчёте на хакатоне показывайте метрики отдельно на **Real-only test** (честная оценка) и, при необходимости, на **Real + Synthetic**.
3. **Метрики:**
   - **Классификация схем:** `Macro-F1` (чтобы редкие схемы вроде *пирамиды* не терялись за частым *банковским фишингом*) и `PR-AUC` для бинарного детектора риска.
   - **Кластеризация кампаний:** `ARI` (Adjusted Rand Index), `V-measure` / `NMI` и `Purity` на вручную размеченном подмножестве кампаний.
   - **Обнаружение кампаний (Detection Latency):** среднее/медианное число сообщений $k$ (или минут в симулированном потоке) от первого сообщения новой кампании до момента, когда система собрала $\ge N$ сигналов и подняла алерт кампании, плюс доля ложных алертов (`False Alarm Rate` на потоке нормальных сообщений).

---

### E. Главные технические риски и план Б

1. **Проблемы с установкой `fitrat` (`hfst`) на ноутбуке / в Docker:**
   - *План Б:* переключиться на `UzTransliterator` или `uzbek_latin_cyrillic_converter` (чистый Python, ставится за секунды).
2. **Нехватка размеченных примеров по отдельным схемам на узбекском (особенно кириллица):**
   - *План Б:* использовать zero-shot / few-shot на базе эмбеддингов `multilingual-e5` (сравнение с 5–10 эталонными описаниями каждой схемы на RU и UZ) + правила по ключевым словам и типам индикаторов (`.apk` → вредоносный APK; `t.me/` + «проголосуй/код» → угон Telegram и т.д.).
3. **`tldextract` полезет в сеть при первом запуске за Public Suffix List:**
   - *План Б:* инициализировать `tldextract.TLDExtract(suffix_list_urls=())` с заранее закэшированным локальным snapshot-файлом `public_suffix_list.dat`.
4. **Модель не успеет скачать веса или упадёт по памяти на демо-ноутбуке:**
   - *План Б:* заранее скачать `intfloat/multilingual-e5-small` в папку проекта и загружать через локальный путь (`local_files_only=True`); иметь легковесный фоллбек на TF-IDF (char n-grams 3–5) + граф индикаторов.

---

### F. Чего не нашли

- **Готового датасета под названием «FraudLens»** для SMS/фишинга (под этим названием существуют только репозитории про транзакционный/маркетплейс-фрод и агрегаторы API).
- **Открытых RU/UZ датасетов с мультиклассовой разметкой по 6 схемам мошенничества** (все найденные открытые наборы либо бинарные `spam/phishing vs ham`, либо вообще без фрод-разметки).
- **Публичных открытых дампов локальных узбекских фишинговых доменов (UZ-специфичных)** в формате, аналогичном PhishTank/URLhaus — локальные фишинговые ссылки придётся собирать точечно из постов `cert.cbu.uz` / `uzcert.uz` / `@cyber_102` и проверять эвристиками тайпсквоттинга.
- **Точной лицензии** в открытых кратких метаданных для `Bektemir96az96/Uzbek_and_Russian_Phishing_dataset` и `DmitryKRX/anti_spam_ru` (перед использованием за пределами учебного/хакатонного прототипа нужно проверить `README`/карточку датасета на Hugging Face).

# Fraud Radar Uzbekistan - ТЗ на разработку (версия 1, 19.12.2026, 22:30)

**Что это.** Как построить продукт из `claude/tz-mvp.md`: стек, архитектура, схема БД, контракты, развёртывание, задания для ИИ-агентов.
**Приоритет документов:** `decisions-grill.md` → `tz-mvp.md` → этот документ. Этот документ определяет только «как», а не «что». Если он расходится с ними по функциям, верны они.
**Кто пишет код:** ИИ-агенты. Ризо координирует и принимает работу. Поэтому каждая задача (раздел 17) содержит, какие файлы трогать, что на входе, что на выходе и как проверить готовность.
**Правило 11 проекта:** код пишется только после прямой команды Ризо. Этот документ команды не даёт.

Пометки: **[стартовое]** - число подбирается на данных; **[проверить]** - факт, который нужно проверить до использования; **[решено по умолчанию]** - Ризо поручил решить самостоятельно (19.12, 22:22).

---

## 1. Принятые решения по разработке

| # | Решение | Статус |
|---|---|---|
| D1 | Делаем всё от P0 до P2. Строим по порядку P0 → P1 → P2; следующий уровень начинаем, когда предыдущий проходит сценарий демо | Ризо, 15:41 |
| D2 | Весь код пишет ИИ, Ризо координирует | Ризо, 15:38 |
| D3 | Цель: лёгкий код (минимум зависимостей и строк, маленький образ) и высокая скорость **без урезания функций** | Ризо, 15:45 |
| D4 | Python 3.11, один процесс (монолит): FastAPI + aiogram 3 + фоновые задачи | 15:45 |
| D5 | SQLite (WAL) вместо PostgreSQL; векторы и union-find в памяти (numpy) | 15:45 |
| D6 | Эмбеддинги через ONNX (fastembed), без PyTorch; sklearn только для обучения офлайн, в рантайме веса в numpy | 15:45 |
| D7 | Фронтенд без сборки: Jinja2 + HTMX + Tailwind (CDN), Chart.js, Cytoscape.js | 15:45 |
| D8 | Сервер - AWS (существующий EC2, если ≥2 ГБ RAM и на нём нет важного; иначе новый `t3.small`, Ubuntu 24.04). Домен у ahost, DNS переводится на Elastic IP | Ризо, 15:49-15:51 |
| D9 | ПД: AWS за рубежом, поэтому на демо только публичные, синтетические (помеченные) и тестовые данные; Telegram ID - хэшем. На слайде: «в продакшене - серверы в Узбекистане / у заказчика» | решено по умолчанию |
| D10 | Дизайн в стиле Apple HIG (раздел 13). Навыка `/apple-design` в сессии нет; если он есть у агента локально - использовать его | Ризо, 15:49 |
| D11 | Обработка в две фазы: быстрая (синхронно, ответ гражданину) и медленная (фоновая: кампании, предупреждения, агрегаты) | решено по умолчанию |
| D12 | Склейка по каждому сигналу сразу, а не пакетом | решено по умолчанию |
| D13 | Бот работает через webhook (не polling) на том же FastAPI; локальный резерв - polling | решено по умолчанию |
| D14 | Gemini вызывается по REST через httpx (без SDK), модель задаётся в `.env` | решено по умолчанию |
| D15 | Администрирование (пользователи панели, каналы, пороги) - через CLI и `config.toml`, без экрана в панели | решено по умолчанию |

**Почему не Go или Rust:** тяжёлые вычисления и так идут в C/C++ (ONNX, numpy, rapidfuzz), а самое медленное место - Gemini (1-5 с), на него язык не влияет. Отдельный ML-сервис добавил бы процесс и сетевой вызов.

## 2. Стек и зависимости

**Рантайм (`requirements.txt`, ничего сверх списка без согласования):**

| Пакет | Зачем |
|---|---|
| fastapi, uvicorn[standard] | API, панель, webhook; uvloop + httptools |
| aiogram 3 | Бот |
| aiosqlite | SQLite из async-кода |
| jinja2, python-multipart | Шаблоны, загрузка файлов |
| orjson | Быстрый JSON |
| httpx | Gemini, импорт каналов, загрузка баз угроз |
| selectolax | Разбор HTML `t.me/s/...` |
| fastembed | Эмбеддинги (ONNX Runtime) |
| numpy | Классификатор, риск, поиск похожих |
| rapidfuzz | Похожесть домена на бренд |
| tldextract | Разбор домена, **локальный снимок PSL** (без сети) |
| pyaxmlparser | Манифест APK без запуска |
| apscheduler | Периодические задачи |
| bcrypt, itsdangerous | Пароли панели, подписанная cookie-сессия |

`idna`, `hashlib`, `unicodedata`, `re` - стандартные или приходят транзитивно.

**Только для обучения (`requirements-ml.txt`, в образ не входят):** scikit-learn, pandas, datasets (Hugging Face), pytest.

**Модель эмбеддингов [проверить]:** взять мультиязычную модель из списка, который поддерживает fastembed (кандидат - `paraphrase-multilingual-MiniLM-L12-v2`, 384 измерения). Если fastembed поддерживает `multilingual-e5-small` - сравнить обе на валидации и взять лучшую по Macro-F1 (отдельно RU и UZ). Если квантованная версия теряет больше 2 пунктов F1, взять неквантованную.

## 3. Архитектура

```
Telegram ──webhook──┐
Mini app / сайт ────┤
                    ▼
            FastAPI (один процесс, uvloop)
   ┌────────────────┼───────────────────────────────┐
   │ Быстрая фаза (синхронно)                        │
   │ [Gemini: изображение/аудио → текст]             │
   │ → язык → транслит → индикаторы → маскирование    │
   │ → эмбеддинг → схема → признаки → риск A/B/C      │
   │ → причины → похожие → ответ                      │
   └────────────────┬───────────────────────────────┘
                    ▼ asyncio-очередь (в памяти)
   ┌─────────────────────────────────────────────────┐
   │ Медленная фаза (фоновый воркер)                  │
   │ запись в БД → склейка (union-find + cos)         │
   │ → карточка кампании / статус → агрегаты          │
   │ → правило предупреждения → рассылка или очередь  │
   └─────────────────────────────────────────────────┘
   APScheduler: импорт каналов (3 мин), статусы кампаний (10 мин),
                базы угроз (6 ч), бэкап SQLite (1 ч)
                    ▼
            SQLite (WAL) + память: матрица эмбеддингов,
            union-find, индекс индикаторов, множества баз угроз
```

**Правила процесса:**
1. В БД пишет только воркер медленной фазы и обработчики панели через один общий `aiosqlite`-коннект с очередью записи. Чтение идёт из любых мест.
2. При старте процесс загружает из БД эмбеддинги, кластеры и индекс индикаторов в память (цель ≤10 с на 50 тыс. сигналов).
3. Если медленная фаза упала, ответ гражданину уже отправлен. Ошибка уходит в лог, сигнал помечается `processing_error` и подхватывается при следующем старте.
4. Агрегаты для панели (число сигналов, рост за 24 ч, языки, демография) обновляются при добавлении сигнала, а не считаются на каждом открытии страницы.

## 4. Структура репозитория

```
open_data/
  app/
    main.py              # FastAPI, старт/стоп, загрузка состояния в память
    config.py            # .env + config.toml
    db/schema.sql        # DDL (раздел 5)
    db/repo.py           # все SQL-запросы, больше нигде SQL нет
    core/types.py        # dataclass-контракты (раздел 6)
    pipeline/lang.py     # язык
    pipeline/translit.py # узб. кириллица → латиница
    pipeline/indicators.py
    pipeline/masking.py
    pipeline/extract.py  # Gemini: изображение/аудио → текст
    analysis/embed.py    # fastembed, кэш модели
    analysis/scheme.py   # классификатор схемы (numpy)
    analysis/features.py # признаки риска (decisions п. 15.5)
    analysis/risk.py     # ЛР + пороги + жёсткие правила + причины
    analysis/links.py    # домены, бренды, punycode
    analysis/apk.py      # манифест, разрешения, хэш
    analysis/feeds.py    # URLhaus, OpenPhish, MalwareBazaar - загрузка и множества
    analysis/similar.py  # матрица эмбеддингов, top-k
    analysis/service.py  # analyze(SignalInput) -> AnalysisResult (быстрая фаза)
    campaigns/engine.py  # union-find, склейка, статусы, слияние/разделение
    warnings/service.py  # правило, тексты, рассылка, отзыв
    ingest/channels.py   # t.me/s, архив и новые посты
    ingest/fraudlens.py  # разовая загрузка
    bot/handlers.py      # aiogram
    bot/texts/{ru,uz}.toml
    web/routes_public.py # mini app / сайт, /api/check
    web/routes_panel.py  # панель
    web/templates/*.html
    web/static/app.css   # только то, чего нет в Tailwind
    cli.py               # create-user, backfill, seed-demo, recompute
  ml/
    build_dataset.py     # сбор и разметка, сплит по кампаниям
    train.py             # схема + риск → artifacts/
    evaluate.py          # метрики → artifacts/metrics.json
    dictionaries/{ru,uz}.toml   # словари признаков (п. 15.6)
  artifacts/             # scheme.npz, risk.npz, thresholds.json, metrics.json
  data/                  # opendata/*.csv, brands.toml, channels.toml
  tests/                 # pytest, по файлу на модуль
  scripts/smoke.py       # сквозная проверка
  Dockerfile, docker-compose.yml, Caddyfile, .env.example, config.toml, Makefile
```

## 5. Схема БД (SQLite)

```sql
PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;

CREATE TABLE reporter (            -- профиль отдельно от текстов
  id TEXT PRIMARY KEY,             -- sha256(salt + telegram_id) или 'web:'+uuid
  lang TEXT, age_group TEXT, gender TEXT, region TEXT,
  subscribed INTEGER DEFAULT 0, asked_profile INTEGER DEFAULT 0,
  created_at INTEGER
);
CREATE TABLE signal (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL CHECK(source IN ('citizen','channel','dataset','synthetic','legit')),
  channel TEXT,                    -- bot / web / имя канала / fraudlens
  ts INTEGER NOT NULL,             -- время события (для поста - дата поста)
  raw_type TEXT CHECK(raw_type IN ('text','image','audio','apk','url')),
  text_masked TEXT,                -- маскированный текст (заявитель скрыт)
  text_norm TEXT,                  -- транслит + нормализация, для анализа
  lang TEXT CHECK(lang IN ('ru','uz_lat','uz_cyr','mixed','other')),
  scheme TEXT, risk REAL, level TEXT CHECK(level IN ('A','B','C','N')), -- N = недостаточно данных
  reasons TEXT,                    -- JSON
  cluster_id INTEGER,              -- union-find корень на момент записи
  reporter_id TEXT REFERENCES reporter(id),
  counted INTEGER DEFAULT 1,       -- 0, если превышен лимит частоты (п. 15.14)
  processing_error TEXT,
  embedding BLOB                   -- float32, 384*4 байт
);
CREATE INDEX signal_ts ON signal(ts); CREATE INDEX signal_cluster ON signal(cluster_id);
CREATE TABLE indicator (
  id INTEGER PRIMARY KEY,
  type TEXT CHECK(type IN ('domain','url','phone','card','handle','apk_hash','brand')),
  value TEXT NOT NULL,             -- полностью (только для аналитика)
  in_feed INTEGER DEFAULT 0, first_seen INTEGER, last_seen INTEGER,
  UNIQUE(type, value)
);
CREATE TABLE signal_indicator (signal_id INTEGER, indicator_id INTEGER, PRIMARY KEY(signal_id, indicator_id));
CREATE TABLE campaign (
  id INTEGER PRIMARY KEY,          -- = корень кластера на момент создания карточки
  scheme TEXT, status TEXT CHECK(status IN ('new','active','quiet','resumed')),
  verdict TEXT DEFAULT 'unchecked' CHECK(verdict IN ('real','false','unchecked')),
  created_at INTEGER, first_signal_at INTEGER, last_signal_at INTEGER,
  signal_count INTEGER, reporter_count INTEGER, share_c REAL,
  growth_24h INTEGER, langs TEXT, merged_into INTEGER, warning_state TEXT
);
CREATE TABLE channel_post (
  channel TEXT, post_id INTEGER, ts INTEGER, text TEXT, url TEXT,
  quote TEXT, signal_id INTEGER,   -- quote: цитата мошенника, если найдена (п. 15.8)
  PRIMARY KEY(channel, post_id)
);
CREATE TABLE warning (
  id INTEGER PRIMARY KEY, campaign_id INTEGER, text_ru TEXT, text_uz TEXT,
  mode TEXT CHECK(mode IN ('auto','analyst')), state TEXT CHECK(state IN ('queued','sent','rejected','recalled')),
  created_at INTEGER, sent_at INTEGER, recipients INTEGER, recalled_at INTEGER, actor TEXT
);
CREATE TABLE organization (id INTEGER PRIMARY KEY, name TEXT, kind TEXT CHECK(kind IN ('operator','cbu','mvd','bank')), brands TEXT);
CREATE TABLE panel_user (id INTEGER PRIMARY KEY, login TEXT UNIQUE, pw_hash TEXT, org_id INTEGER, role TEXT CHECK(role IN ('analyst','admin')));
CREATE TABLE action_log (id INTEGER PRIMARY KEY, actor TEXT, org_id INTEGER, action TEXT, object_type TEXT, object_id INTEGER, payload TEXT, ts INTEGER);
```

Все решения системы (уровень, кампания, предупреждение) и действия аналитика пишутся в `action_log` (`actor = 'system'` или логин).

## 6. Контракты модулей

```python
@dataclass
class SignalInput:
    source: str; channel: str; ts: int; raw_type: str
    text: str | None; file_bytes: bytes | None; mime: str | None
    reporter_id: str | None; ui_lang: str  # 'ru' | 'uz'

@dataclass
class Indicator: type: str; value: str; owner: str  # 'scammer' | 'reporter'

@dataclass
class Reason: code: str; weight: float; text_ru: str; text_uz: str

@dataclass
class AnalysisResult:
    status: str                 # 'ok' | 'insufficient' | 'failed'
    extracted_text: str         # маскированный
    lang: str; scheme: str; scheme_conf: float
    risk: float; level: str     # A/B/C или N
    reasons: list[Reason]       # 2-4 для B/C; для A - что проверено
    indicators: list[Indicator] # только owner='scammer' уходят в БД полностью
    similar: list[dict]         # до 5: signal_id, ts, campaign_id, cos
    campaign_hint: dict | None  # {'campaign_id', 'reporters', 'days'} из похожих
    embedding: np.ndarray
```

**Функции (сигнатуры обязательны):**
- `lang.detect(text) -> str`
- `translit.cyr_to_lat(text) -> str` (своя таблица, без библиотек; ў→o', ғ→g', ш→sh, ч→ch, ҳ→h, қ→q, ё→yo, ю→yu, я→ya, е→e/ye в начале слова)
- `indicators.extract(text) -> list[Indicator]` (URL, домены, `.apk`, телефоны +998 и иностранные, карты 16 цифр с проверкой Луна, @handle, `t.me/...`, бренды из `brands.toml`)
- `masking.apply(text, indicators) -> str` - карта, номер и имя заявителя маскируются (`8600 **** **** 1234`, `+998 ** *** ** 67`). Карта или номер считаются мошенническими, если рядом слова-маркеры из словаря («переведите на», «karta raqami»...), иначе - заявителя. В Gemini уходит только результат `apply`.
- `extract.from_image(bytes) -> str`, `extract.from_audio(bytes, mime) -> str` - таймаут 25 с, 1 повтор; при ошибке `ExtractUnavailable`.
- `service.analyze(SignalInput) -> AnalysisResult` - вся быстрая фаза.
- `engine.add(signal_id, result) -> ClusterUpdate`, `engine.merge(a, b, actor)`, `engine.split(signal_id, actor)`, `engine.tick_statuses(now)`.
- `warnings.evaluate(campaign) -> 'auto' | 'queue' | None`, `warnings.send(warning_id)`, `warnings.recall(warning_id, actor)`.

## 7. ML (офлайн обучение, онлайн numpy)

**7.1 Данные** (`ml/build_dataset.py`):
1. FraudLens [проверить существование и версию]: загрузить, привести категории к кодам схем, `source='dataset'`.
2. Посты каналов: в обучение - только цитата мошенника (`channel_post.quote`), пост без цитаты - только в склейку и статистику (п. 15.8).
3. Узбекские примеры: ≥150 (латиница + кириллица), ≥150 RU негативов и ≥150 UZ негативов, из них ≥1/3 сложные; отдельно «гибриды» (п. 15.7). Собирает команда (раздел 18).
4. Синтетика - только в train, `source='synthetic'`, отдельные метрики.
5. Разбиение train/val/test по кампаниям (группы = общий индикатор или вручную размеченный `campaign_label`).

**7.2 Коды схем:** `malware_apk, tg_takeover, prepayment, trading, pyramid, bank_call, online_credit, other, not_fraud`. Платежи в играх → `other`.

**7.3 Классификатор схемы:** мультиномиальная логистическая регрессия на `[эмбеддинг ⊕ флаги индикаторов]`. Экспорт: `artifacts/scheme.npz` (W, b, classes, feature_names). Онлайн: `softmax(x @ W + b)`.

**7.4 Риск** (решения п. 15): бинарная ЛР на признаках п. 15.5. Значения признаков:
- 0/1 флаги: `.apk`, домен-двойник бренда, punycode / смешение алфавитов, домен в URLhaus / OpenPhish, сокращатель ссылок, официальный домен бренда, просьба кода / пароля, данные карты (срок, CVV), перевод / предоплата, установить приложение, срочность, угроза, выигрыш / нереальная доходность (флаги из словарей RU / UZ, по нормализованному тексту);
- `p_not_fraud` из классификатора схемы;
- `max_cos_confirmed` - максимальное сходство с сообщениями кампаний `verdict='real'` и размеченных мошеннических примеров.

Экспорт: `artifacts/risk.npz` (w, b, feature_names, mean/std) + `thresholds.json` (`t_a`, `t_c`), подобранные на val под цели: доля мошеннических в C ≥90%, в A ≤10% [стартовое]. Внутреннее число обрезается до [0,01; 0,99].

**7.5 Жёсткие правила C** (порядок проверки, первое сработавшее - первая причина): индикатор из кампании `verdict='real'`; домен или URL в URLhaus / OpenPhish; SHA-256 APK в списке MalwareBazaar. Неподтверждённая кампания риск не повышает; «ложная» не снижает.

**7.6 Недостаточно данных:** после извлечения <15 символов значимого текста и нет индикаторов → `level='N'`, «Недостаточно данных для оценки» + что извлечено. Голая ссылка оценивается по домену.

**7.7 Причины:** для B и C - 2-4 признака с наибольшим вкладом `w_i * x_i` (только положительные), жёсткое правило первым; тексты из `bot/texts/*.toml` по коду признака. Для A - список проверенного + оговорка (п. 15.3). Gemini причины не пишет.

**7.8 Метрики** (`ml/evaluate.py` → `artifacts/metrics.json`, панель только показывает): Macro-F1 и confusion matrix схем (RU, UZ отдельно); доли мошеннических в A / B / C (RU, UZ, real, synthetic); N → K; purity и ARI склейки на размеченных кампаниях; скорость: на каком сигнале и через сколько часов кампания получила карточку относительно первого поста канала (оговорка: даты постов).

## 8. Кампании (`campaigns/engine.py`)

1. **Кластер** есть у каждого сигнала. Состояние в памяти: union-find по `signal_id`, словарь `indicator_value → root`, матрица эмбеддингов, вектор схем.
2. **Новый сигнал** (если `counted=1` и уровень не A и не N):
   - для каждого индикатора `owner='scammer'` (кроме `brand`): если индикатор уже встречался - `union` с его кластером;
   - иначе: top-1 по косинусу среди сигналов той же схемы за 30 дней; если `cos ≥ τ` [стартовое 0,85, подобрать по purity] - `union`;
   - иначе новый кластер.
   Если сигнал связал два кластера с карточками - карточки сливаются, младшая получает `merged_into`.
3. **Карточка кампании** создаётся, когда в кластере ≥5 учитываемых сигналов за 72 ч [стартовое].
4. **Статусы** (`tick_statuses` раз в 10 мин): `new` - первые 24 ч; `active` - после 24 ч при сигналах за 7 дней; `quiet` - 7 дней без сигналов; `resumed` - новый сигнал в `quiet`-кампанию.
5. **Ручные действия** (`merge`, `split`, `verdict`) пишутся в `action_log`; `split` создаёт отдельный кластер для сигнала и запрещает автоматическое повторное слияние этой пары (`split_block`).
6. **Счётчики карточки** обновляются инкрементально: `signal_count`, `reporter_count` (посты каналов считаются отдельными источниками), `share_c`, `growth_24h`, `langs`, демография.
7. **Индикаторы `brand`** не склеивают кластеры: иначе все упоминания Payme слипнутся в одну кампанию.

## 9. Предупреждения (`warnings/service.py`)

1. После каждого обновления карточки - `evaluate`:
   - **auto**, если одновременно: есть вредоносный индикатор (домен-двойник, APK, попадание в базы) + `share_c ≥ 0,70` + `reporter_count ≥ 10` [стартовое];
   - иначе **queue** (если предупреждения ещё нет).
2. **Текст:** Gemini по обезличенной карточке (схема, 3 маскированных примера, индикаторы-домены) → RU и UZ, ≤600 символов, формат «что происходит / как выглядит / что делать». При недоступности Gemini - шаблон по схеме из `texts/*.toml`. Номера карт и телефонов в текст не попадают никогда (проверка regex перед отправкой).
3. **Рассылка:** подписчикам на их языке, ≤20 сообщений в секунду, ошибки `Forbidden` (бот заблокирован) снимают подписку. Итог (`recipients`) пишется в `warning` и `action_log`.
4. **Отзыв:** один POST → шаблонное исправление тем же получателям, `state='recalled'`.
5. **Повтор:** по одной кампании не больше одного предупреждения за 24 ч; при `resumed` - новое предупреждение через то же правило.

## 10. Импорт каналов и холодный старт

1. **Каналы** - `data/channels.toml` (кандидаты из исследования: `cyber_102`, `cert_cbu`, `uzcert` [проверить точные username и что веб-превью открыто]).
2. **Источник:** публичная веб-версия `https://t.me/s/<channel>`; архив - постранично через `?before=<post_id>`. Без аккаунта Telegram и без API-ключей.
3. **Новые посты:** раз в 3 мин, ключ `(channel, post_id)`, повторов нет. Пауза между каналами 2 с; при 429 или ошибке - пропуск до следующего цикла.
4. **Цитата мошенника:** блок цитаты или текст в кавычках / после «пример сообщения:» (правила в `ingest/channels.py`); если нет - `quote=NULL`.
5. Каждый пост → `SignalInput(source='channel')` → тот же конвейер (без ответа гражданину).
6. **Холодный старт** (`cli.py backfill`): FraudLens + архив каналов, затем `recompute` (склейка по датам событий, чтобы статусы и скорость считались честно).
7. **Демо-данные** (`cli.py seed-demo`): только помеченная синтетика, `source='synthetic'`; в панели бейдж «синтетика».

## 11. Бот (`bot/`)

1. `/start` → выбор языка (кнопки «O'zbekcha» / «Русский»), сохраняется в `reporter.lang`.
2. **Вход:** текст, пересланное сообщение, фото / документ-изображение, голосовое / аудио / видеосообщение (звук), документ `.apk`. Каждый вход сразу получает «Проверяю…» (≤1 с), затем это сообщение редактируется в результат.
3. **Ограничения Telegram:** Bot API скачивает файлы только до 20 МБ. Поэтому через бота APK и аудио ≤20 МБ; для больших файлов бот даёт ссылку на mini app (там до 50 МБ). Аудио ≤3 мин.
4. **Ответ** - формат `tz-mvp` п. 7: уровень с цветом, схема, причины, «похоже на кампанию…» (если `campaign_hint`), «что делать» по схеме.
5. **После первого ответа** - вопросы профиля (возраст, пол, регион, кнопка «Пропустить»), один раз; затем предложение подписки. `/stop` - отписка, `/lang` - смена языка.
6. **Лимит:** >20 сигналов в час от одного пользователя → сигнал сохраняется с `counted=0`, ответ приходит как обычно.
7. **Ошибки:** Gemini недоступен → для изображения и аудио «перешлите текстом»; любой сбой → «Не удалось проанализировать» + что извлечено. Исключения не доходят до пользователя.

## 12. Веб: mini app, сайт, панель, API

**Публичное:**

| Метод и путь | Что делает |
|---|---|
| `GET /` | Форма проверки (она же mini app): текст, файл, язык; в Telegram берёт тему и язык из `Telegram.WebApp` |
| `POST /api/check` | multipart: `text` и/или `file`; ответ - JSON `AnalysisResult` для гражданина (уровень, схема, причины, совет, кампания), **без числа риска и без полных индикаторов** |
| `POST /api/profile`, `POST /api/subscribe` | Профиль и подписка из mini app; проверка `initData` по токену бота |
| `POST /tg/webhook` | Webhook бота с секретным заголовком |
| `GET /health` | Статус процесса, БД, Gemini, возраст баз угроз |
| `GET /opendata/aggregates.csv` | Схема × регион × неделя × возраст × пол × число; ячейки <10 скрыты (P2) |

**Панель (`/panel`, вход по логину, cookie-сессия 12 ч):**

| Путь | Экран |
|---|---|
| `/panel` | Список кампаний: схема, статус, сигналы, рост за 24 ч, языки, первый и последний сигнал, бейдж предупреждения; фильтры (схема, статус, вердикт, источник) и сортировка через HTMX |
| `/panel/c/{id}` | Карточка: индикаторы (полностью), динамика (Chart.js по дням), примеры (маскированные), языки, демография, вклады признаков риска, кнопки: вердикт, объединить, отделить сигнал, предупреждение |
| `/panel/c/{id}/export.csv`, `.json` | Выгрузка индикаторов (`tz-mvp` п. 4.6), потоком |
| `/panel/c/{id}/graph.json` | Узлы - сигналы и индикаторы, рёбра - связи; рисует Cytoscape (P2) |
| `/panel/queue` | Очередь предупреждений: текст RU / UZ (редактируемый), подтвердить, отклонить; отправленные - кнопка «Отозвать» |
| `/panel/regions` | Базовая линия из `data/opendata/*.csv` + сигналы по регионам, обе подписи из `tz-mvp` п. 4.6 |
| `/panel/metrics` | Из `artifacts/metrics.json` + живой N → K |
| `POST /panel/...` | Действия; каждое пишется в `action_log` |

**Права (P2):** `org.kind in ('operator','cbu','mvd')` - все кампании; `bank` - только кампании, где есть индикатор `brand` из `organization.brands`. До P2 - одна организация `operator`.

## 13. Дизайн (Apple HIG)

1. Шрифт: `-apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, system-ui, sans-serif`; размеры 13/15/17/22/28.
2. Сетка 8 px, отступы 16/24, скругления 12 px (карточки) и 8 px (кнопки), тени мягкие (`0 1px 3px rgba(0,0,0,.08)`).
3. Цвета: фон `#F5F5F7` / тёмный `#000`; карточки `#FFF` / `#1C1C1E`; акцент `#0A84FF`; уровни: A `#34C759`, B `#FF9F0A`, C `#FF3B30`, N `#8E8E93`. Цвет никогда не единственный носитель смысла: рядом всегда буква и слово.
4. Светлая и тёмная тема через `prefers-color-scheme`; mini app берёт `themeParams` Telegram.
5. Панель: боковое меню (Кампании, Очередь, Регионы, Метрики), таблицы без рамок с разделителями, фиксированная шапка, пустые состояния с пояснением.
6. Синтетика и данные каналов отмечены бейджами «синтетика» / «канал» везде, где видны сигналы.
7. Без внешних шрифтов и иконок-пакетов: иконки - inline SVG (до 10 штук).

## 14. Нефункциональные требования

| Параметр | Цель |
|---|---|
| «Проверяю…» | ≤1 с |
| Ответ на текст (сервер, p95) | ≤1 с |
| Изображение / аудио | ≤30 с (Gemini 25 с + 1 повтор) |
| Страница панели (p95) | ≤200 мс при 50 тыс. сигналов |
| Выгрузка 10 тыс. индикаторов | ≤1 с |
| Старт процесса | ≤20 с |
| Память процесса | ≤1,5 ГБ |
| Образ Docker | ≤600 МБ |
| Нагрузка | 50 одновременных `/api/check` с текстом без ошибок |

**Безопасность:** ссылки не открываются, файлы не запускаются (APK читается только как zip для манифеста; zip-bomb защита - лимит распакованного манифеста 5 МБ); загрузки держатся в памяти и не пишутся на диск; секреты только в `.env`; панель - bcrypt, cookie `HttpOnly; Secure; SameSite=Lax`, CSRF-токен в формах; публичный `/api/check` - лимит 30 запросов в минуту с IP.
**Логи:** JSON в stdout + `action_log`. Полные тексты и индикаторы в stdout не пишутся.
**Бэкап:** `sqlite3 .backup` раз в час в `/data/backup`, хранить 24.

## 15. Развёртывание

1. **Сервер:** проверить существующие EC2 (RAM, что запущено). Если подходит - использовать; иначе `t3.small`, Ubuntu 24.04, диск 20 ГБ. Привязать **Elastic IP**.
2. **Security Group:** 80, 443 - всем; 22 - только IP Ризо.
3. **DNS в ahost:** `A @` и `A www` → Elastic IP, TTL 300; старые A / AAAA удалить. Домен [уточнить у Ризо].
4. **Docker Compose:** `app` (uvicorn, 1 воркер - из-за SQLite и состояния в памяти) + `caddy` (HTTPS автоматически). Том `./data` для БД, моделей, бэкапов.
5. **Бот:** `setWebhook https://<домен>/tg/webhook` с `secret_token`; в BotFather - кнопка меню на mini app `https://<домен>/`.
6. **Обновление:** `git pull && docker compose up -d --build`; модель эмбеддингов и базы угроз кладутся в том, а не в образ.
7. **Резерв:** тот же compose на ноутбуке с `BOT_MODE=polling` и копией `data/`; видео демо.
8. **`.env`:** `BOT_TOKEN, WEBHOOK_SECRET, GEMINI_API_KEY, GEMINI_MODEL, DOMAIN, SESSION_SECRET, REPORTER_SALT, BOT_MODE`.

## 16. Проверка и приёмка

1. **Тест на каждый модуль** (`tests/test_<модуль>.py`), запуск `make test` ≤30 с, без сети (Gemini и Telegram подменяются).
2. **Обязательные тестовые случаи:** узбекская кириллица и латиница; смешанный текст; карта заявителя и карта мошенника в одном сообщении; домен `paymе.uz` с кириллической «е»; punycode; голая ссылка; «привет» → N; APK с `READ_SMS`; два кластера, связанные третьим сигналом; `split` не сливается обратно; авторассылка не срабатывает на официальном домене бренда.
3. **`scripts/smoke.py`** против развёрнутого сервера: 10 сообщений одной схемы (разные номера, RU и UZ, текст и картинка) → одна кампания, выгрузка скачивается, `/health` зелёный.
4. **Приёмка продукта** - сценарий демо `tz-mvp` п. 9 целиком, на сервере.
5. **Атака на бота** (решения п. 11.4): час попыток сломать - пустые, огромные, битые файлы, спам.

## 17. Задания для ИИ-агентов (волны)

Агенты одной волны работают параллельно и не трогают чужие файлы. Каждое задание закрыто, когда тесты зелёные и Ризо проверил критерий готовности.

| Волна | Задание | Файлы | Критерий готовности |
|---|---|---|---|
| **0** (одна) | Каркас: репо, config, schema.sql, repo.py, types.py, main.py с `/health`, Dockerfile, compose, Caddyfile, Makefile, pytest | всё базовое | `make test` и `docker compose up` работают; `/health` = ok |
| **1** | A. Текст: lang, translit, indicators, masking | `pipeline/*` кроме extract | Тесты из 16.2 по тексту |
| 1 | B. Ссылки, базы угроз, APK | `analysis/links.py, feeds.py, apk.py` | Двойники, punycode, хэш, разрешения |
| 1 | C. Импорт каналов + FraudLens + backfill | `ingest/*`, `cli.py backfill` | Архив каналов в БД без повторов |
| 1 | D. ML: датасет, обучение, оценка, артефакты | `ml/*`, `artifacts/*` | `metrics.json` с RU / UZ отдельно |
| 1 | E. Gemini-извлечение | `pipeline/extract.py` | 5 скриншотов и 3 аудио RU / UZ дают текст; таймауты |
| **2** | F. Анализ: embed, scheme, features, risk, similar, service | `analysis/*` остальное | `analyze()` по контракту, текст ≤1 с |
| 2 | G. Кампании | `campaigns/*` | Тесты склейки, статусов, слияния |
| 2 | H. Бот P0 | `bot/*` | Текст и скриншот → ответ по формату |
| 2 | I. Панель P0: вход, список, карточка, выгрузка, метрики | `web/routes_panel.py`, шаблоны | Сценарий демо шаги 1-3, 6 |
| **3** (P1) | J. Предупреждения, очередь, отзыв | `warnings/*`, `/panel/queue` | Шаг 4 демо |
| 3 | K. Аудио в боте, профиль, подписка, планировщик импорта, Регионы | `bot/*`, `ingest/*`, `/panel/regions` | Новый пост канала в панели ≤5 мин |
| **4** (P2) | L. APK в боте, граф, mini app, права организаций, `/opendata` | соответствующие | Каждое по своему пункту `tz-mvp` |
| **5** | M. Развёртывание, smoke, seed-demo, бэкап | `scripts/*`, сервер | `smoke.py` зелёный на домене |

**Контрольные точки** [решено по умолчанию; в 20:00 первая точка прошла без кода, поэтому сдвинуто]:
- **КТ1 - 02:00:** P0 проходит сценарий демо на сервере. Если нет - P2 уходит на слайд «следующие шаги», P1 делается только по пунктам J и K.
- **КТ2 - 05:00:** P1 готов, начинается P2.
- **Заморозка функций - 06:00** (или за 3 ч до защиты, что раньше): дальше только ошибки, пороги, метрики, видео.
- **За 60 мин до защиты** код не трогаем.

## 18. Что ИИ сделать не может - нужно от команды

| Что | Блокирует | Кто |
|---|---|---|
| Проверить FraudLens (существует, версия, лицензия) | D | ML |
| ≥150 UZ примеров мошенничества, по ≥150 RU и UZ негативов, «гибриды» | D, метрики UZ | ML / PR |
| Словари признаков RU / UZ (10-20 фраз на признак) | D, F | ML / PR |
| Тексты «что делать» по 9 схемам и шаблоны причин RU / UZ | H, J | PR |
| Региональная базовая линия (МВД 1-008-0031 / SIAT 246 / 1269) в CSV - data.egov.uz из облака недоступен | K | PR |
| Токен бота, ключ Gemini, домен, доступ к AWS (Chrome с консолью или доступ к экрану) | 0, M | Ризо |
| Время и формат защиты | КТ | Организаторы |

## 19. Открытые вопросы разработки

| Вопрос | Решение по умолчанию, если ответа нет |
|---|---|
| Какой домен и поддомены | `<домен>/` - mini app, `<домен>/panel` - панель |
| Существующий EC2 подходит? | Новый `t3.small` |
| Модель эмбеддингов | Лучшая по Macro-F1 из поддерживаемых fastembed |
| Точные username каналов | Проверить, что `t.me/s/<канал>` открывается; нерабочие убрать |
| ЗРУ-547 и Gemini (зарубежный API) | В Gemini только маскированный текст; на слайде - локальная модель в продакшене |

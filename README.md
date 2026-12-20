# Fraud Radar Uzbekistan

Граждане пересылают подозрительные сообщения (текст, скриншот, голосовое, ссылку, APK) в Telegram-бот или на сайт и сразу получают уровень риска A/B/C, тип схемы, причины и что делать. Похожие жалобы склеиваются в кампании; аналитики оператора, ЦБ, МВД и банков видят кампании в панели, выгружают индикаторы и рассылают предупреждения подписчикам.

Главные документы: `docs/decisions-grill.md` → `docs/tz-mvp.md` → `docs/tz-dev.md`.

## Где что

| Адрес | Что |
|---|---|
| `/` | проверка сообщения (это же Telegram mini app) |
| `/panel` | панель аналитика (вход по логину) |
| `/opendata/aggregates.csv` | обезличенные итоги, только ячейки с n ≥ 10 |
| `/health` | состояние сервиса |

## Локально

```bash
uv venv .venv && uv pip install -r requirements.txt -r requirements-ml.txt
make test                      # офлайн: хеш-эмбеддер, без бота
python -m ml.train             # artifacts/: модели, пороги, metrics.json
python -m app.cli backfill --fraudlens --channels
python -m app.cli seed-demo    # синтетика, бейдж «синтетика»
python -m app.cli create-user --login analyst --role admin   # пароль - в data/.panel_users.toml
make run
```

## Сервер

Lightsail `fraud-radar` (52.59.86.239), `/opt/fraudradar`, Docker Compose: `app` (uvicorn, 1 процесс) + `caddy` (HTTPS).
Ключи - только в `/opt/fraudradar/.env` (образец `.env.example`). Данные - `/opt/fraudradar/data` (SQLite, модели, бэкапы каждый час).

```bash
cd /opt/fraudradar && docker compose up -d --build
docker compose exec app python -m app.cli stats
```

## Честно о данных

- Узбекских размеченных жалоб пока нет: мошеннические примеры на узбекском - синтетика (`source='synthetic'`, бейдж).
- FraudLens - посты российских антифрод-каналов (`source='dataset'`), каналы МВД и ЦБ - `source='channel'`.
- Разметка для обучения автоматическая; метрики и ограничения - на странице «Метрики» и в `artifacts/metrics.json`.
- Словари, тексты причин и советов, узбекские формулировки - черновик ИИ, утвердить командой.

## Лицензия

Код - [MIT](LICENSE). Библиотеки в `app/web/static/vendor` (htmx, Chart.js, Cytoscape.js) распространяются под своими лицензиями. Данные в `data/opendata` взяты из открытых источников; условия использования - у источников (ссылки указаны в самих файлах).

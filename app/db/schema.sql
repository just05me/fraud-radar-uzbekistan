PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

-- профиль заявителя хранится отдельно от текстов
CREATE TABLE IF NOT EXISTS reporter (
  id TEXT PRIMARY KEY,                 -- sha256(salt + telegram_id) или 'web:'+uuid
  lang TEXT, age_group TEXT, gender TEXT, region TEXT,
  subscribed INTEGER DEFAULT 0, asked_profile INTEGER DEFAULT 0,
  created_at INTEGER
);
-- chat_id хранится только у подписчиков (нужен для рассылки), удаляется при /stop
CREATE TABLE IF NOT EXISTS subscriber (
  reporter_id TEXT PRIMARY KEY,
  chat_id INTEGER NOT NULL, lang TEXT, since INTEGER
);
CREATE TABLE IF NOT EXISTS signal (
  id INTEGER PRIMARY KEY,
  source TEXT NOT NULL CHECK(source IN ('citizen','channel','dataset','synthetic','legit')),
  channel TEXT,
  ts INTEGER NOT NULL,
  raw_type TEXT CHECK(raw_type IN ('text','image','audio','apk','url')),
  text_masked TEXT,
  text_norm TEXT,
  lang TEXT CHECK(lang IN ('ru','uz_lat','uz_cyr','mixed','other')),
  scheme TEXT, scheme_conf REAL, risk REAL,
  level TEXT CHECK(level IN ('A','B','C','N')),
  reasons TEXT, meta TEXT,
  cluster_id INTEGER, campaign_id INTEGER,
  reporter_id TEXT,
  counted INTEGER DEFAULT 1,
  processing_error TEXT,
  ext_ref TEXT,
  embedding BLOB
);
CREATE INDEX IF NOT EXISTS signal_ts ON signal(ts);
CREATE INDEX IF NOT EXISTS signal_cluster ON signal(cluster_id);
CREATE INDEX IF NOT EXISTS signal_campaign ON signal(campaign_id);
CREATE INDEX IF NOT EXISTS signal_reporter ON signal(reporter_id, ts);
CREATE UNIQUE INDEX IF NOT EXISTS signal_ext ON signal(ext_ref);

CREATE TABLE IF NOT EXISTS indicator (
  id INTEGER PRIMARY KEY,
  type TEXT CHECK(type IN ('domain','url','phone','card','handle','apk_hash','brand')),
  value TEXT NOT NULL,                 -- полностью, только для аналитика
  in_feed INTEGER DEFAULT 0, first_seen INTEGER, last_seen INTEGER,
  UNIQUE(type, value)
);
CREATE TABLE IF NOT EXISTS signal_indicator (
  signal_id INTEGER, indicator_id INTEGER,
  PRIMARY KEY(signal_id, indicator_id)
);
CREATE INDEX IF NOT EXISTS si_indicator ON signal_indicator(indicator_id);

CREATE TABLE IF NOT EXISTS campaign (
  id INTEGER PRIMARY KEY,
  root INTEGER,
  scheme TEXT, status TEXT CHECK(status IN ('new','active','quiet','resumed')),
  verdict TEXT DEFAULT 'unchecked' CHECK(verdict IN ('real','false','unchecked')),
  created_at INTEGER, first_signal_at INTEGER, last_signal_at INTEGER, resumed_at INTEGER,
  signal_count INTEGER DEFAULT 0, reporter_count INTEGER DEFAULT 0, share_c REAL DEFAULT 0,
  growth_24h INTEGER DEFAULT 0, langs TEXT, sources TEXT, brands TEXT,
  malicious INTEGER DEFAULT 0, created_at_signal INTEGER, created_after_hours REAL,
  merged_into INTEGER, warning_state TEXT, updated_at INTEGER
);
CREATE INDEX IF NOT EXISTS campaign_last ON campaign(last_signal_at);

CREATE TABLE IF NOT EXISTS split_block (
  signal_id INTEGER, campaign_id INTEGER,
  PRIMARY KEY(signal_id, campaign_id)
);

CREATE TABLE IF NOT EXISTS channel_post (
  channel TEXT, post_id INTEGER, ts INTEGER, text TEXT, url TEXT,
  quote TEXT, signal_id INTEGER,       -- quote: цитата мошенника, если найдена (п. 15.8)
  PRIMARY KEY(channel, post_id)
);

CREATE TABLE IF NOT EXISTS warning (
  id INTEGER PRIMARY KEY, campaign_id INTEGER, text_ru TEXT, text_uz TEXT,
  mode TEXT CHECK(mode IN ('auto','analyst')),
  state TEXT CHECK(state IN ('queued','sent','rejected','recalled')),
  created_at INTEGER, sent_at INTEGER, recipients INTEGER DEFAULT 0, recalled_at INTEGER,
  actor TEXT, generator TEXT
);
CREATE TABLE IF NOT EXISTS warning_recipient (
  warning_id INTEGER, chat_id INTEGER, lang TEXT,
  PRIMARY KEY(warning_id, chat_id)
);

CREATE TABLE IF NOT EXISTS organization (
  id INTEGER PRIMARY KEY, name TEXT,
  kind TEXT CHECK(kind IN ('operator','cbu','mvd','bank')),
  brands TEXT                          -- JSON-список брендов банка
);
CREATE TABLE IF NOT EXISTS panel_user (
  id INTEGER PRIMARY KEY, login TEXT UNIQUE, pw_hash TEXT, org_id INTEGER,
  role TEXT CHECK(role IN ('analyst','admin'))
);
CREATE TABLE IF NOT EXISTS action_log (
  id INTEGER PRIMARY KEY, actor TEXT, org_id INTEGER, action TEXT,
  object_type TEXT, object_id INTEGER, payload TEXT, ts INTEGER
);
CREATE INDEX IF NOT EXISTS action_ts ON action_log(ts);

CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);

-- одноразовые ссылки входа аналитика из сайта в Telegram-бот (живут 10 минут)
CREATE TABLE IF NOT EXISTS bot_login_link (
  token TEXT PRIMARY KEY, login TEXT NOT NULL,
  created_at INTEGER, expires_at INTEGER NOT NULL, used_at INTEGER
);

-- база известных мошеннических схем (9 категорий ЦБ)
CREATE TABLE IF NOT EXISTS scheme_catalog (
  id INTEGER PRIMARY KEY,
  code TEXT UNIQUE NOT NULL,
  title TEXT NOT NULL,
  summary TEXT NOT NULL,
  description TEXT NOT NULL,
  signs_json TEXT NOT NULL,
  advice_json TEXT NOT NULL,
  updated_at INTEGER NOT NULL,
  published INTEGER NOT NULL DEFAULT 1
);

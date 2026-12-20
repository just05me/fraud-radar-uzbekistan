"""Settings: secrets from .env (never logged), tunables from config.toml."""
from __future__ import annotations

import os
import secrets
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE); real environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

DATA = Path(os.environ.get("DATA_DIR") or ROOT / "data")
ARTIFACTS = Path(os.environ.get("ARTIFACTS_DIR") or ROOT / "artifacts")


def _secret(name: str) -> str:
    """Secret from env; otherwise generated once and kept in data/.secrets.toml."""
    val = os.environ.get(name, "")
    if val:
        return val
    path = DATA / ".secrets.toml"
    store = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if name not in store:
        store[name] = secrets.token_urlsafe(32)
        DATA.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f'{k} = "{v}"\n' for k, v in store.items()), encoding="utf-8")
        path.chmod(0o600)
    return store[name]


@dataclass
class Settings:
    bot_token: str
    bot_mode: str  # webhook | polling | off
    webhook_secret: str
    gemini_key: str
    gemini_model: str
    domain: str
    session_secret: str
    reporter_salt: str
    embed_model: str
    db_path: Path
    cfg: dict

    @property
    def base_url(self) -> str:
        return f"https://{self.domain}" if self.domain else "http://localhost:8000"

    def c(self, section: str, key: str, default=None):
        return self.cfg.get(section, {}).get(key, default)


def load() -> Settings:
    cfg_path = Path(os.environ.get("CONFIG_TOML") or ROOT / "config.toml")
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    token = os.environ.get("BOT_TOKEN", "")
    domain = os.environ.get("DOMAIN", "")
    mode = os.environ.get("BOT_MODE", "") or ("off" if not token else ("webhook" if domain else "polling"))
    if not token:
        mode = "off"
    return Settings(
        bot_token=token,
        bot_mode=mode,
        webhook_secret=_secret("WEBHOOK_SECRET"),
        gemini_key=os.environ.get("GEMINI_API_KEY", ""),
        gemini_model=os.environ.get("GEMINI_MODEL", "") or "gemini-3.5-flash-lite",
        domain=domain,
        session_secret=_secret("SESSION_SECRET"),
        reporter_salt=_secret("REPORTER_SALT"),
        embed_model=os.environ.get("EMBED_MODEL", "") or "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        db_path=Path(os.environ.get("DB_PATH") or DATA / "fraudradar.db"),
        cfg=cfg,
    )


settings = load()

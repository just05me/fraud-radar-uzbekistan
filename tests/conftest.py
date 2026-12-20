"""Tests run offline: hash embedder, no bot, temporary database. Env must be set before app modules import."""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="fraudradar-test-")
os.environ["EMBED_MODEL"] = "hash"
os.environ["BOT_MODE"] = "off"
os.environ["DB_PATH"] = os.path.join(_TMP, "test.db")
os.environ.pop("BOT_TOKEN", None)
os.environ.pop("GEMINI_API_KEY", None)

import asyncio  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture()
def run():
    """Run a coroutine in a fresh event loop (no pytest-asyncio dependency)."""
    def _run(coro):
        return asyncio.run(coro)
    return _run


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "t.db"

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from app.core.config import get_settings
from app.main import create_app
from app.models.db import Base, get_engine, reset_db_engine


@pytest_asyncio.fixture
async def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    db_file = tmp_path / "test_paystubr.db"
    vault_dir = tmp_path / "vault"
    test_db_url = os.environ.get("TEST_DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    monkeypatch.setenv("DATABASE_URL", test_db_url)
    monkeypatch.setenv("LOCAL_VAULT_PATH", str(vault_dir))
    monkeypatch.setenv("REGISTRATION_MODE", "INVITE_ONLY")
    monkeypatch.setenv("BOOTSTRAP_INVITE_CODE", "test-bootstrap-code")
    monkeypatch.setenv("SESSION_SECRET_KEY", "test-session-secret-key-at-least-32-chars!!")
    monkeypatch.setenv("VAULT_MASTER_KEY", "test-master-vault-key-at-least-32-chars!!")

    get_settings.cache_clear()
    reset_db_engine(test_db_url)

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8080") as ac:
        yield ac

    await engine.dispose()

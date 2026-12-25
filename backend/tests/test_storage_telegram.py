"""Tests for the Telegram storage backend wiring (Telethon client mocked).

These cover the lifecycle logic that only misbehaves against real Telegram
credentials: attribute wiring, channel-resolution fallbacks and idempotent
start/stop. Real-network behaviour is verified by the deploy workflow, which
runs a full upload/download round trip against the live channel.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services import storage_telegram
from app.services.storage_base import StorageError
from app.services.storage_telegram import TelegramStorage

pytestmark = pytest.mark.asyncio

CHANNEL_ID = 6019000945
MARKED_ID = -1006019000945


class FakeSession:
    """Stand-in for telethon.sessions.StringSession."""

    def __init__(self, value: str = "") -> None:
        self.value = value


class FakeClient:
    """Minimal stand-in for telethon.TelegramClient (no cached entities)."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.connected = False
        self.disconnected = False
        self.session = SimpleNamespace(get_input_entity=self._get_input_entity)

    def _get_input_entity(self, peer):
        raise ValueError("entity not cached")

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.disconnected = True

    async def is_user_authorized(self):
        return True

    async def get_entity(self, peer):
        # simulate a session without cached entities
        raise ValueError("Could not find the input entity")

    async def __call__(self, request):
        raise RuntimeError("channels.GetChannels unavailable")

    async def iter_dialogs(self):
        yield SimpleNamespace(
            id=MARKED_ID,
            name="Storage Channel",
            entity=SimpleNamespace(title="Storage Channel", id=MARKED_ID),
        )


def _settings(tmp_path, **overrides) -> Settings:
    values = {
        "data_dir": str(tmp_path),
        "jwt_secret": "x" * 40,
        "telegram_api_id": 12345,
        "telegram_api_hash": "hash",
        "telegram_session": "session-string",
        "telegram_channel_id": CHANNEL_ID,
    }
    values.update(overrides)
    return Settings(**values)


def _patch(monkeypatch, client_cls):
    monkeypatch.setattr(storage_telegram, "TelegramClient", client_cls)
    monkeypatch.setattr(storage_telegram, "build_session", lambda value: FakeSession(value))


async def test_start_connect_and_resolve_channel(tmp_path, monkeypatch):
    _patch(monkeypatch, FakeClient)
    storage = TelegramStorage(_settings(tmp_path))
    await storage.start()
    health = await storage.health()
    assert health["mode"] == "telegram"
    assert health["connected"] is True
    assert health["channel"] == "Storage Channel"
    await storage.stop()
    assert (await storage.health())["connected"] is False


async def test_resolve_channel_uses_cached_entity(tmp_path, monkeypatch):
    class CachedEntityClient(FakeClient):
        async def get_entity(self, peer):
            return SimpleNamespace(title="Cached Channel", id=MARKED_ID)

        async def iter_dialogs(self):
            raise AssertionError("dialogs scan should not be needed")

    _patch(monkeypatch, CachedEntityClient)
    storage = TelegramStorage(_settings(tmp_path))
    await storage.start()
    assert (await storage.health())["channel"] == "Cached Channel"
    await storage.stop()


async def test_start_is_idempotent(tmp_path, monkeypatch):
    _patch(monkeypatch, FakeClient)
    storage = TelegramStorage(_settings(tmp_path))
    await storage.start()
    client = storage._client
    await storage.start()  # must not build a second client
    assert storage._client is client
    await storage.stop()


async def test_missing_credentials_raise(tmp_path):
    storage = TelegramStorage(_settings(tmp_path, telegram_session=""))
    with pytest.raises(StorageError):
        await storage.start()


async def test_channel_id_normalisation():
    settings = Settings(telegram_channel_id=-1006019000945)
    assert settings.channel_id == CHANNEL_ID


async def test_health_reports_degraded_when_channel_missing(tmp_path, monkeypatch):
    class NoChannelClient(FakeClient):
        async def iter_dialogs(self):
            return
            yield  # pragma: no cover - empty generator

    _patch(monkeypatch, NoChannelClient)
    storage = TelegramStorage(_settings(tmp_path))
    with pytest.raises(StorageError):
        await storage.start()
    health = await storage.health()
    assert health["connected"] is False
    assert health["detail"]

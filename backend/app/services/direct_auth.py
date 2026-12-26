"""Login broker for the direct (device -> Telegram) upload mode.

The browser needs a Telegram session of the *user's own* account to post
into its private storage channel. The application server performs the login
(the Telegram API id/hash never leave the server) and hands the resulting
session to the browser, which then keeps it in its own storage.

Only the login travels through the server - the file bytes never do.
"""
from __future__ import annotations

import asyncio
import logging

from telethon import TelegramClient
from telethon.errors import (
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

from ..config import Settings

log = logging.getLogger("skyvault.direct")

# Telegram does not like a lot of parallel logins from one api id.
_LOGIN_LOCK = asyncio.Lock()


class LoginError(Exception):
    """The login could not be completed."""


class TelegramLoginBroker:
    """Signs a user account in so the browser can talk to Telegram itself."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _client(self) -> TelegramClient:
        if not self._settings.telegram_api_id or not self._settings.telegram_api_hash:
            raise LoginError("this server has no Telegram credentials configured")
        return TelegramClient(
            StringSession(),
            int(self._settings.telegram_api_id),
            self._settings.telegram_api_hash,
        )

    async def request_code(self, phone: str) -> str:
        """Ask Telegram to send a login code to ``phone``."""
        phone = phone.strip()
        if not phone:
            raise LoginError("a phone number is required")
        async with _LOGIN_LOCK:
            client = self._client()
            try:
                await client.connect()
                sent = await client.send_code_request(phone)
                return str(sent.phone_code_hash)
            except PhoneNumberInvalidError as exc:
                raise LoginError("Telegram does not know this phone number") from exc
            except Exception as exc:  # noqa: BLE001
                log.warning("Telegram login failed: %s", exc)
                raise LoginError("Telegram refused to send a login code") from exc
            finally:
                await client.disconnect()

    async def sign_in(
        self,
        phone: str,
        code: str,
        phone_code_hash: str,
        password: str | None = None,
    ) -> str:
        """Finish the login and return the session string of the account."""
        async with _LOGIN_LOCK:
            client = self._client()
            try:
                await client.connect()
                try:
                    await client.sign_in(phone.strip(), code.strip(), phone_code_hash)
                except SessionPasswordNeededError:
                    if not password:
                        raise LoginError("this account has a two factor password") from None
                    await client.sign_in(password=password)
                except PhoneCodeInvalidError as exc:
                    raise LoginError("the login code is not valid") from exc
                return client.session.save()
            except LoginError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("Telegram sign in failed: %s", exc)
                raise LoginError("Telegram refused the login") from exc
            finally:
                await client.disconnect()

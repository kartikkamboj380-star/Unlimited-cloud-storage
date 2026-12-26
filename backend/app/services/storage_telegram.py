"""Telegram MTProto storage backend.

Storage layout: every file chunk ("part") is uploaded as a document into the
user's private storage channel. The caption carries a compact JSON envelope
(file id, part index, owner, total size) so the database can be rebuilt from
the channel alone in case of disaster recovery.

Performance: Telethon's built-in upload is sequential, so this backend ships a
custom parallel uploader/downloader built on exported MTProto senders (multiple
concurrent connections to the file DC), with an automatic fallback to the
sequential Telethon path when internals are unavailable.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from telethon import TelegramClient, functions, types, utils
from telethon.errors import FileMigrateError, FileReferenceExpiredError, FloodWaitError
from telethon.helpers import generate_random_long
from telethon.network import MTProtoSender
from telethon.tl.alltlobjects import LAYER
from telethon.tl.custom import InputSizedFile

from ..config import Settings
from .storage_base import PartHandle, StorageBackend, StorageError
from .telegram_session import build_session

log = logging.getLogger("skyvault.telegram")

PART_BLOCK = 512 * 1024  # MTProto upload part size (max 512KB, multiple of 1024)


def _file_md5(path: str) -> hashlib._Hash:
    """MD5 of a file, computed in strict byte order.

    Telegram verifies this checksum for files <= 10 MiB, so it has to match
    the file exactly - it can never be computed from concurrently uploaded
    blocks.
    """
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest
CHUNK_ALIGN = 4096       # GetFile offset/limit must be 4096-aligned


class _SenderPool:
    """A small pool of independent MTProto senders to one DC for parallel RPCs."""

    def __init__(self, client: TelegramClient, dc_id: int, size: int) -> None:
        self._client = client
        self.dc_id = dc_id
        self._size = max(1, size)
        self._queue: asyncio.Queue[MTProtoSender] = asyncio.Queue()
        self._senders: list[MTProtoSender] = []
        self._started = False
        self._create_lock = asyncio.Lock()

    async def _make_sender(self) -> MTProtoSender:
        client = self._client
        async with self._create_lock:
            dc = await client._get_dc(self.dc_id)  # noqa: SLF001 - deliberate, version-pinned
            if self.dc_id == client.session.dc_id:
                sender = MTProtoSender(client.session.auth_key, loggers=client._log)  # noqa: SLF001
                await sender.connect(
                    client._connection(  # noqa: SLF001
                        dc.ip_address, dc.port, dc.id,
                        loggers=client._log, proxy=client._proxy, local_addr=client._local_addr,
                    )
                )
                init = copy.deepcopy(client._init_request)  # noqa: SLF001
                init.query = functions.help.GetConfigRequest()
                await sender.send(functions.InvokeWithLayerRequest(LAYER, init))
            else:
                sender = await client._create_exported_sender(self.dc_id)  # noqa: SLF001
            sender.dc_id = self.dc_id
            self._senders.append(sender)
            return sender

    async def start(self) -> None:
        if self._started:
            return
        for _ in range(self._size):
            self._queue.put_nowait(await self._make_sender())
        self._started = True

    async def _replace(self, broken: MTProtoSender) -> MTProtoSender:
        try:
            await broken.disconnect()
        except Exception:  # noqa: BLE001
            pass
        if broken in self._senders:
            self._senders.remove(broken)
        fresh = await self._make_sender()
        return fresh

    async def send(self, request: Any) -> Any:
        sender = await self._queue.get()
        try:
            try:
                return await sender.send(request)
            except FloodWaitError as exc:
                if exc.seconds > 60:
                    self._queue.put_nowait(sender)
                    raise
                log.warning("FloodWait %ss on dc%s; sleeping once", exc.seconds, self.dc_id)
                await asyncio.sleep(exc.seconds + 1)
                return await sender.send(request)
            except (ConnectionError, OSError):
                fresh = await self._replace(sender)
                self._queue.put_nowait(fresh)
                raise
        except Exception:  # noqa: BLE001
            # ensure the queue never drains on unexpected errors
            if self._queue.qsize() == 0 and self._senders and sender not in self._senders:
                pass
            raise
        finally:
            if sender in self._senders and self._queue.qsize() < self._size:
                self._queue.put_nowait(sender)

    async def stop(self) -> None:
        for sender in self._senders:
            try:
                await sender.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self._senders.clear()
        self._started = False


class _TgPartHandle(PartHandle):
    def __init__(self, ref: int, size: int, loc: Any, dc_id: int) -> None:
        super().__init__(ref=ref, size=size)
        self.loc = loc
        self.dc_id = dc_id


class TelegramStorage(StorageBackend):
    mode = "telegram"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: TelegramClient | None = None
        self._entity: Any = None
        self._pools: dict[int, _SenderPool] = {}
        self._pool_lock = asyncio.Lock()
        self._send_lock = asyncio.Lock()
        self._authorized = False
        self._started = False
        self._channel_title = ""
        self._parallel = True  # gracefully degraded at runtime if internals missing

    # ---------------------------------------------------------------- lifecycle

    async def start(self) -> None:
        s = self._settings
        if not s.telegram_api_id or not s.telegram_api_hash or not s.telegram_session:
            raise StorageError(
                "Telegram credentials missing: set TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION"
            )
        if not s.channel_id:
            raise StorageError("TELEGRAM_CHANNEL_ID missing or invalid")
        if self._started and self._authorized and self._entity is not None:
            return
        client = TelegramClient(
            build_session(s.telegram_session),
            s.telegram_api_id,
            s.telegram_api_hash,
            connection_retries=5,
            retry_delay=2,
            flood_sleep_threshold=60,
            device_model="SkyVault",
            system_version="1.0",
            app_version=s.version,
        )
        self._client = client
        await client.connect()
        self._authorized = await client.is_user_authorized()
        if not self._authorized:
            raise StorageError("Telegram session is not authorized (expired or invalid session string)")
        self._entity = await self._resolve_channel()
        self._started = True
        log.info("Telegram storage ready: channel %s (%s)", s.channel_id, self._channel_title)

    async def _resolve_channel(self) -> Any:
        """Resolve the storage channel entity, trying every known strategy.

        A Telegram session string does not carry the channel access hash, so the
        entity usually has to be discovered from the account's own dialog list
        (dialog ids are *marked* -100... integers).
        """
        client = self._client
        assert client is not None
        cid = self._settings.channel_id
        target_marked = utils.get_peer_id(types.PeerChannel(cid))

        # 1) Cached entity (the session already knows the channel)
        try:
            entity = await client.get_entity(types.PeerChannel(cid))
            if entity is not None:
                self._channel_title = getattr(entity, "title", "") or ""
                log.info("Resolved channel %s from the session entity cache", cid)
                return entity
        except Exception as exc:  # noqa: BLE001
            log.debug("get_entity failed for channel %s: %s", cid, exc)

        # 2) Dialog scan — works for any account that is a member of the channel
        try:
            async for dialog in client.iter_dialogs():
                if dialog.id == target_marked:
                    self._channel_title = dialog.name or getattr(dialog.entity, "title", "") or ""
                    log.info("Resolved channel %s from the account dialogs", cid)
                    return dialog.entity
        except Exception as exc:  # noqa: BLE001
            log.debug("dialog scan failed: %s", exc)

        # 3) Server-side resolution when the access hash happens to be known
        try:
            peer = client.session.get_input_entity(types.PeerChannel(cid))
            result = await client(functions.channels.GetChannelsRequest(id=[peer]))
            chats = getattr(result, "chats", None) or []
            if chats:
                self._channel_title = getattr(chats[0], "title", "") or ""
                return chats[0]
        except Exception as exc:  # noqa: BLE001
            log.debug("channels.GetChannels failed for %s: %s", cid, exc)

        raise StorageError(
            f"Storage channel {cid} not found for this Telegram account. "
            "Make sure the session account is a member of the channel and that "
            "TELEGRAM_CHANNEL_ID matches it (e.g. -1006019000945)."
        ) from None

    async def stop(self) -> None:
        for pool in self._pools.values():
            await pool.stop()
        self._pools.clear()
        self._started = False
        self._authorized = False
        self._entity = None
        if self._client:
            try:
                await self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    async def health(self) -> dict:
        return {
            "mode": self.mode,
            "connected": bool(self._authorized and self._entity is not None),
            "channel": self._channel_title or str(self._settings.channel_id),
            "detail": "" if (self._authorized and self._entity is not None) else "not connected",
        }

    # ------------------------------------------------------------------ pools

    async def _pool_for_dc(self, dc_id: int) -> _SenderPool:
        if not self._parallel:
            raise StorageError("parallel pool unavailable")
        async with self._pool_lock:
            pool = self._pools.get(dc_id)
            if pool is None:
                pool = _SenderPool(self._client, dc_id, self._settings.upload_workers)
                try:
                    await pool.start()
                except Exception as exc:  # noqa: BLE001
                    self._parallel = False
                    log.warning("Parallel sender pool unavailable, degrading: %s", exc)
                    raise StorageError("parallel pool unavailable") from exc
                self._pools[dc_id] = pool
            return pool

    # ----------------------------------------------------------------- upload

    async def upload_part(self, path: str, meta: dict, size: int) -> int:
        """Upload one chunk to the storage channel.

        Telegram may answer ``FILE_MIGRATE_X`` when a chunk has to be uploaded
        to another data centre; in that case the chunk is uploaded again to
        the requested DC (and the message is sent through that DC as well).
        """
        assert self._client is not None
        name = f"part-{meta.get('i', 0):04d}.bin"
        caption = self._caption(meta)
        dc_id = self._client.session.dc_id
        last_error: Exception | None = None

        for _attempt in range(3):
            try:
                input_file = await self._upload_input_file(path, size, dc_id, name)
                msg = await self._send_document(input_file, caption, name, dc_id)
                return msg.id
            except FileMigrateError as exc:
                new_dc = int(exc.new_dc)
                log.info("Telegram asked for DC %s while uploading; retrying there", new_dc)
                dc_id = new_dc
                last_error = exc
                continue

        raise StorageError(
            f"Telegram kept requesting a different data centre for this upload: {last_error}"
        ) from last_error

    async def _upload_input_file(self, path: str, size: int, dc_id: int, name: str) -> Any:
        """Upload the chunk contents and return a Telegram input-file handle."""
        try:
            pool = await self._pool_for_dc(dc_id)
        except StorageError:
            pool = None
        if pool is not None:
            return await self._upload_parts(pool, path, size, name)
        # Fall back to Telethon's own (sequential) uploader
        return await self._client.upload_file(path, file_size=size, file_name=name)

    async def _send_document(self, input_file: Any, caption: str, name: str, dc_id: int) -> Any:
        """Send the uploaded chunk as a document in the storage channel."""
        client = self._client
        assert client is not None
        if dc_id == client.session.dc_id:
            return await client.send_file(
                self._entity,
                input_file,
                caption=caption,
                parse_mode=None,
                force_document=True,
                attributes=[types.DocumentAttributeFilename(file_name=name)],
            )
        # The chunk lives in another data centre: send the message through an
        # exported sender for that DC so the file reference stays valid.
        sender = await client._borrow_exported_sender(dc_id)  # noqa: SLF001
        async with self._send_lock:
            original = client._sender  # noqa: SLF001
            client._sender = sender  # noqa: SLF001
            try:
                return await client.send_file(
                    self._entity,
                    input_file,
                    caption=caption,
                    parse_mode=None,
                    force_document=True,
                    attributes=[types.DocumentAttributeFilename(file_name=name)],
                )
            finally:
                client._sender = original  # noqa: SLF001
                await client._return_exported_sender(sender)  # noqa: SLF001

    @staticmethod
    def _caption(meta: dict) -> str:
        payload = {k: meta.get(k) for k in ("v", "f", "i", "n", "t", "o", "nm", "m", "ts") if meta.get(k) is not None}
        return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)[:1000]

    async def _upload_parts(self, pool: _SenderPool, path: str, size: int, name: str) -> Any:
        """Upload a chunk with parallel MTProto part requests.

        The parts are uploaded concurrently, but the MD5 checksum that Telegram
        verifies for files <= 10 MiB is computed in a single sequential pass
        over the file (in a worker thread) so it always matches the real byte
        order of the file.
        """
        part_count = (size + PART_BLOCK - 1) // PART_BLOCK
        file_id = generate_random_long()
        is_big = size > 10 * 1024 * 1024
        md5_task: asyncio.Task[Any] | None = None
        if not is_big:
            # Sequential, in-order checksum - runs concurrently with the upload
            md5_task = asyncio.create_task(asyncio.to_thread(_file_md5, path))

        idx_lock = asyncio.Lock()
        next_idx = 0
        workers = min(self._settings.upload_workers, part_count) or 1

        async def worker() -> None:
            nonlocal next_idx
            with open(path, "rb") as f:
                while True:
                    async with idx_lock:
                        if next_idx >= part_count:
                            return
                        i = next_idx
                        next_idx += 1
                    f.seek(i * PART_BLOCK)
                    block = f.read(PART_BLOCK)
                    if not block:
                        return
                    if is_big:
                        req = functions.upload.SaveBigFilePartRequest(file_id, i, part_count, block)
                    else:
                        # NOTE: SaveFilePartRequest takes (file_id, part, bytes)
                        # - there is no part count for the small-file variant.
                        req = functions.upload.SaveFilePartRequest(file_id, i, block)
                    ok = await pool.send(req)
                    if not ok:
                        raise StorageError(f"Telegram refused part {i} of upload {file_id}")

        try:
            await asyncio.gather(*[worker() for _ in range(workers)])
        except BaseException:
            if md5_task is not None:
                md5_task.cancel()
            raise

        if is_big:
            return types.InputFileBig(file_id, part_count, name)
        digest = await md5_task  # type: ignore[misc]
        return InputSizedFile(file_id, part_count, name, digest, size)

    # --------------------------------------------------------------- download

    async def open_part(self, ref: int) -> PartHandle:
        assert self._client is not None
        # NOTE: Telethon returns a *list* when ``ids`` is a list and a single
        # message when it is a plain id - handle both shapes.
        result = await self._client.get_messages(self._entity, ids=[ref])
        msg = result[0] if isinstance(result, (list, tuple)) and result else result
        if msg is None or isinstance(msg, (list, tuple)):
            raise StorageError(f"stored part {ref} is missing from the channel")
        doc = getattr(msg, "document", None)
        if doc is None:
            raise StorageError(
                f"stored part {ref} has no document (media={getattr(msg, 'media', None)!r})"
            )
        loc = types.InputDocumentFileLocation(
            id=doc.id,
            access_hash=doc.access_hash,
            file_reference=doc.file_reference,
            thumb_size="",
        )
        dc_id = getattr(doc, "dc_id", None) or self._client.session.dc_id
        log.debug(
            "opened part %s: document id=%s size=%s dc=%s", ref, doc.id, doc.size, dc_id
        )
        return _TgPartHandle(ref=ref, size=doc.size, loc=loc, dc_id=dc_id)

    async def read_block(self, handle: PartHandle, offset: int, length: int) -> bytes:
        assert self._client is not None
        tg = handle if isinstance(handle, _TgPartHandle) else None
        if tg is None:
            raise StorageError("bad handle type")
        try:
            pool = await self._pool_for_dc(tg.dc_id)
        except StorageError:
            pool = None
        if pool is None:
            return await self._sequential_read(handle, offset, length)
        try:
            data = await self._get_file(pool, tg, offset, length)
        except FileReferenceExpiredError:
            # the file reference expired: fetch the message again and retry
            fresh = await self.open_part(tg.ref)
            tg.loc = fresh.loc  # type: ignore[attr-defined]
            tg.dc_id = fresh.dc_id  # type: ignore[attr-defined]
            pool = await self._pool_for_dc(tg.dc_id)
            data = await self._get_file(pool, tg, offset, length)
        except FileMigrateError as exc:
            # the file lives in another data centre: continue there
            new_dc = int(exc.new_dc)
            log.info("Telegram asked for DC %s while downloading; continuing there", new_dc)
            tg.dc_id = new_dc  # type: ignore[attr-defined]
            pool = await self._pool_for_dc(new_dc)
            data = await self._get_file(pool, tg, offset, length)
        return data

    async def _get_file(self, pool: _SenderPool, tg: _TgPartHandle, offset: int, length: int) -> bytes:
        """Fetch a block from Telegram and return its raw bytes."""
        request = functions.upload.GetFileRequest(location=tg.loc, offset=offset, limit=length)
        result = await pool.send(request)
        if isinstance(result, types.upload.FileCdnRedirect):
            result = await self._get_cdn_file(result, offset, length)
        if isinstance(result, types.upload.File):
            return bytes(result.bytes)
        if isinstance(result, (bytes, bytearray)):
            return bytes(result)
        raise StorageError(f"unexpected telegram file response: {type(result).__name__}")

    async def _get_cdn_file(self, redirect: Any, offset: int, length: int) -> bytes:
        """Download a block that Telegram redirected to a CDN."""
        client = self._client
        assert client is not None
        try:
            cdn_client = await client._get_cdn_client(redirect)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"could not reach the Telegram CDN: {exc}") from exc
        request = functions.upload.GetCdnFileRequest(
            file_token=redirect.file_token, offset=offset, limit=length
        )
        result = await cdn_client(request)
        if isinstance(result, types.upload.CdnFileReuploadNeeded):
            await cdn_client(
                functions.upload.ReuploadCdnFileRequest(
                    file_token=redirect.file_token, request_token=result.request_token
                )
            )
            result = await cdn_client(request)
        if isinstance(result, types.upload.File):
            return bytes(result.bytes)
        raise StorageError("unexpected telegram CDN file response")

    async def _sequential_read(self, handle: PartHandle, offset: int, length: int) -> bytes:
        assert self._client is not None
        tg = handle  # type: ignore[assignment]
        buf = bytearray()
        async for chunk in self._client.iter_download(
            tg.loc, offset=offset, limit=length, request_size=CHUNK_ALIGN
        ):
            buf.extend(chunk)
            if len(buf) >= length:
                break
        return bytes(buf[:length])

    # ----------------------------------------------------------------- delete

    async def delete_parts(self, refs: list[int]) -> None:
        if not refs or self._client is None:
            return
        for i in range(0, len(refs), 100):
            try:
                await self._client.delete_messages(self._entity, refs[i : i + 100])
            except Exception as exc:  # noqa: BLE001
                log.warning("Failed to delete parts %s: %s", refs[i : i + 100], exc)

    # ------------------------------------------------------- disaster recovery

    async def iter_captions(self) -> AsyncIterator[tuple[int, int, dict]]:
        assert self._client is not None
        async for msg in self._client.iter_messages(self._entity):
            doc = getattr(msg, "document", None)
            if doc is None:
                continue
            text = (msg.message or "").strip()
            if not text.startswith("{"):
                continue
            try:
                meta = json.loads(text)
                if meta.get("v") == 1 and "f" in meta:
                    yield msg.id, doc.size, meta
            except (json.JSONDecodeError, ValueError):
                continue


def build_storage(settings: Settings) -> StorageBackend:
    if settings.telegram_mock:
        from .storage_mock import MockStorage

        return MockStorage(settings.data_path / "mock_channel")
    return TelegramStorage(settings)

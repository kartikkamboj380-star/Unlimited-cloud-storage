"""Telegram MTProto storage backend.

Storage layout: every file chunk ("part") is uploaded as a document into the
user's private storage channel. The caption carries a compact JSON envelope
(file id, part index, owner, total size) so the database can be rebuilt from
the channel alone in case of disaster recovery.

Performance: Telethon's built-in upload is sequential, so this backend ships a
custom parallel uploader/downloader built on exported MTProto senders (multiple
concurrent connections to the file DC), with an automatic fallback to the
sequential Telethon path when internals are unavailable.

Streaming: bytes are forwarded to Telegram block by block (512 KiB per
MTProto request). The server never holds a whole chunk - let alone a whole
file - in memory or on disk.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from telethon import TelegramClient, functions, types, utils
from telethon.errors import FileMigrateError, FileReferenceExpiredError, FloodWaitError
from telethon.helpers import generate_random_long
from telethon.network import MTProtoSender
from telethon.tl.alltlobjects import LAYER
from telethon.tl.custom import InputSizedFile

from ..config import Settings
from .storage_base import (
    ByteFeeder,
    ChunkState,
    ChunkWriter,
    PartHandle,
    StorageBackend,
    StorageError,
    StorageRestart,
)
from .telegram_session import build_session

log = logging.getLogger("skyvault.telegram")

PART_BLOCK = 512 * 1024        # MTProto upload part size (max 512KB, multiple of 1024)
SMALL_FILE_LIMIT = 10 * 1024 * 1024  # Telegram verifies the md5 below this size
CHUNK_ALIGN = 4096             # GetFile offset/limit must be 4096-aligned


def _file_md5(path: str) -> bytes:
    """MD5 of a file, computed in strict byte order.

    Telegram verifies this checksum for files <= 10 MiB, so it has to match
    the file exactly - it can never be computed from concurrently uploaded
    blocks.
    """
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.digest()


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


class _Md5Digest:
    """Adapter that lets a pre-computed digest be used like a hashlib object."""

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def hexdigest(self) -> str:
        return self._raw.hex()

    def digest(self) -> bytes:
        return self._raw


class TelegramChunkWriter(ChunkWriter):
    """Streams one chunk (= one Telegram document) into the storage channel.

    The chunk is uploaded with ``upload.saveBigFilePart`` requests (512 KiB
    each) that are dispatched concurrently, and the document is materialised
    with a single ``messages.sendMedia`` call once every block arrived.
    """

    def __init__(
        self,
        storage: TelegramStorage,
        meta: dict,
        chunk_size: int,
        chunk_index: int,
        state: ChunkState | None = None,
    ) -> None:
        self._st = storage
        self._meta = meta
        self._chunk_size = chunk_size
        self._index = chunk_index
        self._part_count = max(1, (chunk_size + PART_BLOCK - 1) // PART_BLOCK)
        self._small = chunk_size <= SMALL_FILE_LIMIT
        self._file_id = int(state.token) if state else generate_random_long()
        self._written = state.size if state else 0
        self._dispatched = state.size if state else 0
        self._blocks = state.blocks if state else 0
        self._buffer = bytearray()
        self._md5 = hashlib.md5()
        self._pending: set[asyncio.Task] = set()
        self._sem = asyncio.Semaphore(max(1, storage.workers))
        self._finished = False
        self._dc_id = storage.default_dc_id

    # ------------------------------------------------------------------ write

    @property
    def token(self) -> str:
        return str(self._file_id)

    @property
    def blocks(self) -> int:
        return self._blocks

    @property
    def dc_id(self) -> int:
        return self._dc_id

    @dc_id.setter
    def dc_id(self, value: int) -> None:
        self._dc_id = value

    async def sync(self) -> None:
        """Wait until every dispatched block was confirmed by Telegram."""
        if self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=False)

    async def write(self, data: bytes) -> None:
        """Accept bytes of the chunk.

        Telegram expects the parts of a file to be exactly ``PART_BLOCK``
        bytes (except the very last one), so the incoming bytes are buffered
        until a full block is available. Sending the network chunks as they
        arrive would make Telegram assemble the file in the wrong order and
        the MD5 check of small files would fail.
        """
        if self._finished:
            raise StorageError("chunk already finished")
        if not data:
            return
        self._md5.update(data)
        self._written += len(data)
        self._buffer.extend(data)
        while len(self._buffer) >= PART_BLOCK:
            block = bytes(self._buffer[:PART_BLOCK])
            del self._buffer[:PART_BLOCK]
            self._dispatched += PART_BLOCK
            await self._dispatch(block)

    async def _dispatch(self, block: bytes) -> None:
        index = self._blocks
        self._blocks += 1
        task = asyncio.ensure_future(self._send_block(index, block))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _send_block(self, index: int, block: bytes) -> None:
        async with self._sem:
            pool = await self._st._pool_for_dc(self._dc_id)  # noqa: SLF001
            if self._small:
                req = functions.upload.SaveFilePartRequest(self._file_id, index, block)
            else:
                req = functions.upload.SaveBigFilePartRequest(
                    self._file_id, index, self._part_count, block
                )
            ok = await pool.send(req)
            if ok is False:
                raise StorageError(f"Telegram refused block {index} of {self._file_id}")

    # ----------------------------------------------------------------- finish

    async def finish(self, digest: bytes | None = None) -> int:
        if self._finished:
            raise StorageError("chunk already finished")
        if self._buffer:
            # the last part of the file is allowed to be shorter
            block = bytes(self._buffer)
            self._buffer.clear()
            self._dispatched += len(block)
            await self._dispatch(block)
        if self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=False)
        name = f"part-{self._index:04d}.bin"
        caption = self._st._caption(self._meta)  # noqa: SLF001
        try:
            if self._small:
                md5 = _Md5Digest(digest) if digest is not None else self._md5
                input_file: Any = InputSizedFile(
                    self._file_id, self._part_count, name, md5, self._written
                )
            else:
                input_file = types.InputFileBig(self._file_id, self._part_count, name)
            msg = await self._st._send_document(input_file, caption, name, self._dc_id)  # noqa: SLF001
        except FileMigrateError as exc:
            log.warning("Telegram asked for DC %s while uploading a chunk", exc.new_dc)
            raise StorageRestart(
                f"chunk must be re-uploaded to dc{exc.new_dc}", dc_id=int(exc.new_dc)
            ) from exc
        self._finished = True
        return int(msg.id)

    @property
    def requires_digest(self) -> bool:
        """Telegram verifies the MD5 of every chunk that is <= 10 MiB."""
        return self._small


    async def abort(self) -> None:
        for task in list(self._pending):
            if not task.done():
                task.cancel()
        self._pending.clear()
        self._finished = True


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
        # private channels (one per user) that were created by this process
        self._chat_entities: dict[int, Any] = {}
        self._dc_override: int | None = None  # set while re-uploading after a DC migration

    # ---------------------------------------------------------------- lifecycle

    @property
    def client(self) -> TelegramClient:
        assert self._client is not None, "storage backend is not started"
        return self._client

    @property
    def workers(self) -> int:
        return max(1, self._settings.upload_workers)

    @property
    def default_dc_id(self) -> int:
        """DC the session is connected to (2 is Telegram's main file DC)."""
        if self._client is None:
            return 2
        return self._client.session.dc_id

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

        # 2) Dialog scan - works for any account that is a member of the channel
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

    async def open_chunk(
        self,
        meta: dict,
        chunk_size: int,
        chunk_index: int,
        state: ChunkState | None = None,
    ) -> TelegramChunkWriter:
        writer = TelegramChunkWriter(self, meta, chunk_size, chunk_index, state)
        if self._dc_override is not None:
            writer.dc_id = self._dc_override
        return writer

    async def upload_stream(
        self,
        chunks: AsyncIterator[bytes],
        meta: dict,
        total_size: int,
        chunk_size: int,
    ) -> list[int]:
        """Stream ``total_size`` bytes into ``chunk_size`` sized Telegram files."""
        refs: list[int] = []
        offset = 0
        chunk_index = 0
        feeder = ByteFeeder(chunks.__aiter__())
        try:
            while offset < total_size:
                this_size = min(chunk_size, total_size - offset)
                writer = await self.open_chunk(dict(meta, i=chunk_index), this_size, chunk_index)
                remaining = this_size
                try:
                    while remaining > 0:
                        try:
                            data = await feeder.next_block(remaining)
                        except StopAsyncIteration:
                            raise StorageError(
                                f"upload stream ended after {offset} of {total_size} bytes"
                            ) from None
                        if not data:
                            continue
                        await writer.write(data)
                        remaining -= len(data)
                    refs.append(await writer.finish())
                except StorageRestart:
                    await writer.abort()
                    raise
                except BaseException:
                    await writer.abort()
                    raise
                offset += this_size
                chunk_index += 1
        finally:
            await feeder.close()
        return refs

    async def upload_part(self, path: str, meta: dict, size: int) -> int:
        """Upload one chunk that already exists on disk (legacy helper).

        Unlike the streaming path this can transparently restart the upload
        when Telegram asks for a different data centre, because the bytes are
        still available on disk.
        """

        async def _reader() -> AsyncIterator[bytes]:
            with open(path, "rb") as handle:
                while True:
                    block = handle.read(PART_BLOCK)
                    if not block:
                        break
                    yield block

        last_error: Exception | None = None
        for _attempt in range(3):
            try:
                refs = await self.upload_stream(_reader(), meta, size, max(size, 1))
                if not refs:
                    raise StorageError("empty chunk")
                self._dc_override = None
                return refs[0]
            except StorageRestart as exc:
                last_error = exc
                self._dc_override = exc.dc_id
                log.info("Re-uploading chunk to dc%s as requested by Telegram", exc.dc_id)
        self._dc_override = None
        raise StorageError(
            f"Telegram kept requesting a different data centre for this upload: {last_error}"
        ) from last_error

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

    # --------------------------------------------------------------- download

    async def _entity_for(self, chat_id: int | None) -> Any:
        """Return the chat entity of ``chat_id`` (the shared channel by default)."""
        assert self._client is not None
        if not chat_id or chat_id == self._settings.channel_id:
            return self._entity
        if chat_id in self._chat_entities:
            return self._chat_entities[chat_id]
        entity = await self._client.get_entity(chat_id)
        self._chat_entities[chat_id] = entity
        return entity

    async def create_user_channel(self, title: str) -> tuple[int, str]:
        """Create a private channel for one user and return (chat id, invite link).

        The user joins the channel with their own Telegram account, so the
        device can upload into it directly - the application server never sees
        the bytes. The channel holds the files of exactly one account.
        """
        assert self._client is not None
        created = await self._client(
            functions.channels.CreateChannelRequest(
                title=title[:64],
                about="SkyVault private storage",
                megagroup=False,
            )
        )
        entity = None
        for chat in getattr(created, "chats", None) or []:
            entity = chat
            break
        if entity is None:
            raise StorageError("could not create the private storage channel")
        self._chat_entities[int(entity.id)] = entity
        invite = await self._client(
            functions.messages.ExportChatInviteRequest(
                peer=entity,
                title="SkyVault",
                request_approval=False,
                expire_date=int(time.time()) + 3600,
                usage_limit=1,
            )
        )
        link = getattr(invite, "link", None)
        if not link:
            raise StorageError("could not create an invite link for the private channel")
        return int(entity.id), str(link)

    async def export_invite_link(self, chat_id: int) -> str:
        """Export a single use invite link for a private channel."""
        assert self._client is not None
        entity = await self._entity_for(chat_id)
        invite = await self._client(
            functions.messages.ExportChatInviteRequest(
                peer=entity,
                title="SkyVault",
                request_approval=False,
                expire_date=int(time.time()) + 3600,
                usage_limit=1,
            )
        )
        link = getattr(invite, "link", None)
        if not link:
            raise StorageError("could not export an invite link")
        return str(link)

    async def describe_parts(self, chat_id: int, message_ids: list[int]) -> list[dict]:
        """Return the size and caption of the given documents of a channel."""
        assert self._client is not None
        entity = await self._entity_for(chat_id)
        result = await self._client.get_messages(entity, ids=list(message_ids))
        messages = result if isinstance(result, (list, tuple)) else [result]
        out: list[dict] = []
        for msg in messages:
            if msg is None or not hasattr(msg, "document"):
                continue
            out.append(
                {
                    "message_id": int(msg.id),
                    "size": int(msg.document.size),
                    "caption": (msg.message or "")[:1000],
                }
            )
        return out

    async def open_part(self, ref: int, chat_id: int | None = None) -> PartHandle:
        assert self._client is not None
        entity = await self._entity_for(chat_id)
        # NOTE: Telethon returns a *list* when ``ids`` is a list and a single
        # message when it is a plain id - handle both shapes.
        result = await self._client.get_messages(entity, ids=[ref])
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

    async def delete_parts(self, refs: list[int], chat_id: int | None = None) -> None:
        if not refs or self._client is None:
            return
        entity = await self._entity_for(chat_id)
        for i in range(0, len(refs), 100):
            try:
                await self._client.delete_messages(entity, refs[i : i + 100])
            except Exception as exc:  # noqa: BLE001
                log.warning("Failed to delete parts %s: %s", refs[i : i + 100], exc)

    # ------------------------------------------------------- disaster recovery

    async def iter_captions(self, chat_id: int | None = None) -> AsyncIterator[tuple[int, int, dict]]:
        assert self._client is not None
        entity = await self._entity_for(chat_id)
        async for msg in self._client.iter_messages(entity):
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

"""Storage backend interface. Implemented by TelegramStorage (MTProto) and MockStorage (tests/demo).

The backend is *stream oriented*: bytes are handed to a backend in small
blocks and forwarded to the remote store immediately. Nothing ever needs to be
fully materialised in memory or on disk, which is what keeps the server
lightweight even for 100 GB uploads.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


class StorageError(Exception):
    """Storage backend is unavailable or failed."""


class StorageRestart(Exception):
    """A chunk must be uploaded again from its first byte (Telegram DC migration)."""

    def __init__(self, message: str = "chunk must be restarted", dc_id: int | None = None) -> None:
        super().__init__(message)
        self.dc_id = dc_id


@dataclass
class PartHandle:
    """An open handle for byte-range reads of one stored part."""

    ref: int
    size: int


@dataclass
class ChunkState:
    """Resume state of a chunk that was only partially uploaded.

    ``token`` is an opaque backend handle (Telegram's big-file id or the mock
    backend's spool file). ``size``/``blocks`` describe how much of the chunk
    the backend already accepted, so an interrupted upload can continue
    instead of starting over.
    """

    token: str
    size: int
    blocks: int


class ChunkWriter(ABC):
    """Accepts the bytes of one logical chunk (= one stored part).

    Implementations must be tolerant to being re-created with a
    :class:`ChunkState` so that an interrupted upload can continue.
    """

    @property
    @abstractmethod
    def token(self) -> str:
        """Opaque resume token (persisted so a chunk can continue later)."""

    @property
    @abstractmethod
    def blocks(self) -> int:
        """Number of blocks already handed to the backend."""

    @abstractmethod
    async def write(self, data: bytes) -> None:
        """Accept a block of bytes (must be block aligned)."""

    @abstractmethod
    async def sync(self) -> None:
        """Wait until every accepted byte was confirmed by the backend."""

    @abstractmethod
    async def finish(self, digest: bytes | None = None) -> int:
        """Finalise the chunk and return its opaque part ref.

        ``digest`` is the MD5 of the complete chunk when the caller knows it
        (the chunk was assembled from several segments). Backends that let the
        remote store verify a checksum need it - see ``requires_digest``.
        """

    @property
    def requires_digest(self) -> bool:
        """True when the backend needs the chunk's MD5 to store it."""
        return False

    @abstractmethod
    async def abort(self) -> None:
        """Release resources without finalising (best effort)."""


class ByteFeeder:
    """Feeds a byte stream into fixed size pieces without losing bytes.

    A chunk boundary may fall in the middle of a network block, so the
    remainder has to be carried over to the next chunk.
    """

    def __init__(self, source: AsyncIterator[bytes]) -> None:
        self._source = source
        self._pending = b""

    async def next_block(self, max_len: int) -> bytes:
        """Return up to ``max_len`` bytes (at least one) from the stream."""
        if not self._pending:
            self._pending = await self._source.__anext__()
        take = self._pending[:max_len]
        self._pending = self._pending[len(take) :]
        return take

    async def close(self) -> None:
        aclose = getattr(self._source, "aclose", None)
        if aclose is not None:
            await aclose()


class StorageBackend(ABC):
    mode: str = "base"

    @abstractmethod
    async def start(self) -> None:
        """Connect / prepare the backend. May raise StorageError."""

    @abstractmethod
    async def stop(self) -> None:
        """Release resources."""

    @abstractmethod
    async def health(self) -> dict:
        """Return status info for /api/health."""

    @abstractmethod
    async def open_chunk(
        self,
        meta: dict,
        chunk_size: int,
        chunk_index: int,
        state: ChunkState | None = None,
    ) -> ChunkWriter:
        """Open a writer for one chunk of a file.

        When ``state`` is given the writer continues a previously started
        chunk instead of creating a new one.
        """

    @abstractmethod
    async def upload_stream(
        self,
        chunks: AsyncIterator[bytes],
        meta: dict,
        total_size: int,
        chunk_size: int,
    ) -> list[int]:
        """Stream ``total_size`` bytes and return one part ref per chunk."""

    async def upload_part(self, path: str, meta: dict, size: int) -> int:
        """Upload one chunk file; returns an opaque part ref (message id)."""
        raise NotImplementedError

    @abstractmethod
    async def open_part(self, ref: int, chat_id: int | None = None) -> PartHandle:
        """Resolve a part ref into a fresh readable handle.

        ``chat_id`` selects the channel the part lives in (``None`` = the
        shared storage channel).
        """

    @abstractmethod
    async def read_block(self, handle: PartHandle, offset: int, length: int) -> bytes:
        """Read exactly `length` bytes at `offset` (length may be truncated at EOF)."""

    @abstractmethod
    async def delete_parts(self, refs: list[int], chat_id: int | None = None) -> None:
        """Delete stored parts (best effort)."""

    @abstractmethod
    async def iter_captions(self, chat_id: int | None = None) -> AsyncIterator[tuple[int, int, dict]]:
        """Yield (ref, size, meta) for every stored part (disaster recovery scan)."""

"""Storage backend interface. Implemented by TelegramStorage (MTProto) and MockStorage (tests/demo)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


class StorageError(Exception):
    """Storage backend is unavailable or failed."""


@dataclass
class PartHandle:
    """An open handle for byte-range reads of one stored part."""

    ref: int
    size: int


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
    async def upload_part(self, path: str, meta: dict, size: int) -> int:
        """Upload one chunk file; returns an opaque part ref (message id)."""

    @abstractmethod
    async def open_part(self, ref: int) -> PartHandle:
        """Resolve a part ref into a fresh readable handle."""

    @abstractmethod
    async def read_block(self, handle: PartHandle, offset: int, length: int) -> bytes:
        """Read exactly `length` bytes at `offset` (length may be truncated at EOF)."""

    @abstractmethod
    async def delete_parts(self, refs: list[int]) -> None:
        """Delete stored parts (best effort)."""

    @abstractmethod
    async def iter_captions(self) -> AsyncIterator[tuple[int, int, dict]]:
        """Yield (ref, size, meta) for every stored part (disaster recovery scan)."""

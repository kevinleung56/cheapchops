from __future__ import annotations

import gzip
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StoredBlob:
    sha256: str
    storage_key: str
    byte_size: int


class LocalBlobStore:
    """Content-addressed local raw snapshot store (swap for S3 later without touching adapters)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    @staticmethod
    def _safe_extension(extension: str) -> str:
        ext = extension if extension.startswith(".") else f".{extension}"
        if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", ext) is None:
            return ".bin"
        return ext

    def put(self, content: bytes, *, extension: str = ".bin") -> StoredBlob:
        digest = hashlib.sha256(content).hexdigest()
        key = f"{digest[:2]}/{digest}{self._safe_extension(extension)}"
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            # Compress on disk; gzip magic byte allows transparent reads of old raw files.
            path.write_bytes(gzip.compress(content, compresslevel=6))
        return StoredBlob(sha256=digest, storage_key=key, byte_size=len(content))

    def read(self, storage_key: str) -> bytes:
        body = (self.root / storage_key).read_bytes()
        if body[:2] == b"\x1f\x8b":
            return gzip.decompress(body)
        return body

    def delete(self, storage_key: str) -> bool:
        path = self.root / storage_key
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True

"""File storage for contract PDFs when the corpus lives in Postgres.

- VercelBlobStorage: Vercel Blob (free Hobby allowance), via the official Python SDK.
  Needs BLOB_READ_WRITE_TOKEN, which Vercel sets when a Blob store is connected.
- LocalDirBlobStorage: a local folder; for running against Postgres without Vercel.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from src.env import env


def safe_name(filename: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(filename).name).strip("-.") or "contract.pdf"
    return stem[:120]


class BlobStorage:
    kind = "base"

    def put(self, pathname: str, data: bytes) -> str:
        raise NotImplementedError

    def get(self, ref: str) -> bytes:
        raise NotImplementedError

    def delete(self, ref: str) -> None:
        raise NotImplementedError


class VercelBlobStorage(BlobStorage):
    kind = "vercel-blob"

    def __init__(self, access: str = "private"):
        self.access = access

    def put(self, pathname: str, data: bytes) -> str:
        from vercel.blob import sync as blob
        res = blob.put_blob(pathname, data, access=self.access, content_type="application/pdf",
                            add_random_suffix=True)
        return res.pathname

    def get(self, ref: str) -> bytes:
        from vercel.blob import sync as blob
        return bytes(blob.get_blob(ref, access=self.access).body)

    def delete(self, ref: str) -> None:
        from vercel.blob import sync as blob
        blob.delete_blob(ref)


class LocalDirBlobStorage(BlobStorage):
    kind = "local-dir"

    def __init__(self, root: str):
        self.root = Path(root)

    def _path(self, ref: str) -> Path:
        p = (self.root / ref).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError("Invalid storage reference.")
        return p

    def put(self, pathname: str, data: bytes) -> str:
        ref = f"{Path(pathname).parent.as_posix()}/{uuid.uuid4().hex[:8]}-{Path(pathname).name}".lstrip("./")
        p = self._path(ref)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return ref

    def get(self, ref: str) -> bytes:
        return self._path(ref).read_bytes()

    def delete(self, ref: str) -> None:
        self._path(ref).unlink(missing_ok=True)


def default_blob_storage() -> BlobStorage:
    if env("BLOB_READ_WRITE_TOKEN"):
        return VercelBlobStorage(access=env("CONTRACTLENS_BLOB_ACCESS", "private"))
    return LocalDirBlobStorage(env("CONTRACTLENS_BLOB_DIR", "Data/blob"))

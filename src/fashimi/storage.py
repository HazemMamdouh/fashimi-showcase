"""Object storage: a folder locally, a private GCS bucket in the cloud. Same keys in both."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from .config import get_settings

SAFE_KEY = re.compile(r"[0-9]+(/[A-Za-z0-9_\-]+)+\.(png|jpg)")


class Storage(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete_user(self, user_id: int) -> None: ...


def _check(key: str) -> str:
    if not SAFE_KEY.fullmatch(key):
        raise ValueError(f"Unsafe storage key: {key!r}")
    return key


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, key: str, data: bytes) -> None:
        path = self.root / _check(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)  # readers see the old file or the new one, never half of one

    def get(self, key: str) -> bytes:
        return (self.root / _check(key)).read_bytes()

    def delete_user(self, user_id: int) -> None:
        import shutil

        shutil.rmtree(self.root / str(int(user_id)), ignore_errors=True)


class GcsStorage:
    """Uses the ambient service identity (Workload Identity or ADC). No key files."""

    def __init__(self, bucket: str) -> None:
        from google.cloud import storage

        self.bucket = storage.Client().bucket(bucket)

    def put(self, key: str, data: bytes) -> None:
        blob = self.bucket.blob(_check(key))
        blob.cache_control = "private, max-age=0"
        blob.upload_from_string(data, content_type=media_type(key))

    def get(self, key: str) -> bytes:
        from google.api_core.exceptions import NotFound

        try:
            return self.bucket.blob(_check(key)).download_as_bytes()
        except NotFound as exc:
            raise FileNotFoundError(key) from exc

    def delete_user(self, user_id: int) -> None:
        for blob in self.bucket.list_blobs(prefix=f"{int(user_id)}/"):
            blob.delete()


def media_type(key: str) -> str:
    return "image/jpeg" if key.endswith(".jpg") else "image/png"


@lru_cache
def get_storage() -> Storage:
    settings = get_settings()
    return GcsStorage(settings.gcs_bucket) if settings.storage_backend == "gcs" else LocalStorage(settings.storage_dir)

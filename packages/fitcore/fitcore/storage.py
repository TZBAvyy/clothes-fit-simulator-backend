"""File storage shared by the API and the workers: a local folder or an S3-compatible bucket."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional, Protocol

_KEY = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_.\-]*(/[A-Za-z0-9_\-][A-Za-z0-9_.\-]*)*$")


def check_key(key: str) -> str:
    if not _KEY.match(key):
        raise ValueError("Invalid storage key")
    return key


class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...

    def get(self, key: str) -> Optional[bytes]:
        """Return the file, or None if there is none."""
        ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None:
        """Delete every file in a folder."""
        ...

    def ping(self) -> None:
        """Raise if the storage cannot be used."""
        ...


class LocalStorage:
    def __init__(self, root: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / check_key(key)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write then rename, so that readers never see half a file.
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.chmod(temporary, 0o644)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def get(self, key: str) -> Optional[bytes]:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            return None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> None:
        shutil.rmtree(self._path(prefix), ignore_errors=True)

    def ping(self) -> None:
        if not os.access(self.root, os.W_OK):
            raise OSError("Storage folder is not writable")


class S3Storage:
    def __init__(self, bucket: str, endpoint_url: Optional[str] = None, prefix: str = ""):
        import boto3  # only needed for this backend

        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = boto3.client("s3", endpoint_url=endpoint_url or None)

    def _key(self, key: str) -> str:
        check_key(key)
        return f"{self.prefix}/{key}" if self.prefix else key

    def _is_missing(self, error: Exception) -> bool:
        response = getattr(error, "response", {})
        return response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound")

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.client.put_object(Bucket=self.bucket, Key=self._key(key), Body=data, ContentType=content_type)

    def get(self, key: str) -> Optional[bytes]:
        try:
            body: bytes = self.client.get_object(Bucket=self.bucket, Key=self._key(key))["Body"].read()
            return body
        except Exception as error:
            if self._is_missing(error):
                return None
            raise

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except Exception as error:
            if self._is_missing(error):
                return False
            raise

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._key(key))

    def delete_prefix(self, prefix: str) -> None:
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=self._key(prefix) + "/"
        )
        for page in pages:
            for item in page.get("Contents", []):
                self.client.delete_object(Bucket=self.bucket, Key=item["Key"])

    def ping(self) -> None:
        self.client.head_bucket(Bucket=self.bucket)


def storage_from_env(env: Optional[Mapping[str, str]] = None) -> Storage:
    values = os.environ if env is None else env
    backend = values.get("STORAGE_BACKEND", "local")
    if backend == "local":
        return LocalStorage(values.get("STORAGE_DIR", "./data/storage"))
    if backend == "s3":
        return S3Storage(values["S3_BUCKET"], values.get("S3_ENDPOINT_URL"), values.get("S3_PREFIX", ""))
    raise ValueError(f"Unknown STORAGE_BACKEND: {backend!r}")


def put_json(storage: Storage, key: str, data: Any) -> None:
    storage.put(key, json.dumps(data, allow_nan=False).encode("utf-8"), "application/json")


def get_json(storage: Storage, key: str) -> Any:
    data = storage.get(key)
    return None if data is None else json.loads(data)

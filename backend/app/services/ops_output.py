from dataclasses import dataclass
from datetime import timezone
import logging
import secrets

from app.core import clock
from app.services.storage import CloudStorageService, get_storage

logger = logging.getLogger(__name__)

NOT_CLOUD_STORAGE_MESSAGE = "Bucket output needs cloud storage (STORAGE_BACKEND=gcs)."

_CONTENT_TYPES: dict[str, str] = {
    "csv": "text/csv; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
}


class BucketOutputError(Exception):
    """Raised when ops bucket output cannot be written (e.g. non-cloud backend)."""


@dataclass(frozen=True)
class BucketWriteResult:
    bucket_name: str
    object_name: str
    content_type: str
    byte_count: int


def require_cloud_storage() -> CloudStorageService:
    try:
        storage = get_storage()
    except ValueError as exc:
        raise BucketOutputError(NOT_CLOUD_STORAGE_MESSAGE) from exc
    if not isinstance(storage, CloudStorageService):
        raise BucketOutputError(NOT_CLOUD_STORAGE_MESSAGE)
    return storage


def build_ops_object_name(command_name: str, extension: str) -> str:
    ext = extension.lstrip(".").lower()
    if ext not in _CONTENT_TYPES:
        raise ValueError(f"Unsupported ops output extension: {extension}")
    now = clock.get_utc_now()
    if now.tzinfo is None:
        now_utc = now.replace(tzinfo=timezone.utc)
    else:
        now_utc = now.astimezone(timezone.utc)
    stamp = now_utc.strftime("%Y%m%dT%H%M%SZ")
    rand_hex = secrets.token_hex(4)
    return f"ops-exports/{command_name}/{stamp}-{rand_hex}.{ext}"


async def write_ops_text_to_bucket(
    command_name: str,
    text: str,
    *,
    extension: str,
) -> BucketWriteResult:
    ext = extension.lstrip(".").lower()
    if ext not in _CONTENT_TYPES:
        raise ValueError(f"Unsupported ops output extension: {extension}")
    content_type = _CONTENT_TYPES[ext]
    storage = require_cloud_storage()
    object_name = build_ops_object_name(command_name, ext)
    payload = text.encode("utf-8")
    saved_name = await storage.upload_bytes(object_name, payload, content_type)
    logger.info(
        "ops_bucket_write command=%s object=%s bytes=%d",
        command_name,
        saved_name,
        len(payload),
    )
    return BucketWriteResult(
        bucket_name=storage.bucket_name,
        object_name=saved_name,
        content_type=content_type,
        byte_count=len(payload),
    )

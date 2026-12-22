"""Storage abstraction separating LOCAL S3-compatible mode from AWS S3 mode.

In AWS mode (AWS Lambda or STORAGE_MODE=aws), this uses real boto3 S3 client.
In LOCAL mode (STORAGE_MODE=local, default for local dashboard runs), this uses
a filesystem-backed S3-compatible client under local_datalake/<bucket>/ that
preserves object bytes, ContentType, and Metadata sidecars without requiring
any AWS credentials.
"""
from __future__ import annotations

import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCAL_ROOT = PROJECT_ROOT / "local_datalake"
DEFAULT_LOCAL_BUCKET = "local-medallion-datalake"


def get_storage_mode() -> str:
    """Determine active storage mode ('aws' or 'local')."""
    explicit = os.getenv("STORAGE_MODE", "").strip().lower()
    if explicit in {"aws", "local"}:
        return explicit
    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        return "aws"
    return "local"


def get_default_bucket(mode: Optional[str] = None) -> str:
    active_mode = mode or get_storage_mode()
    if active_mode == "aws":
        return os.getenv("DATA_BUCKET", "")
    return os.getenv("LOCAL_BUCKET_NAME") or os.getenv("DATA_BUCKET") or DEFAULT_LOCAL_BUCKET


def get_local_root() -> Path:
    custom = os.getenv("LOCAL_DATALAKE_ROOT")
    return Path(custom).resolve() if custom else DEFAULT_LOCAL_ROOT


class LocalObjectNotFoundError(FileNotFoundError):
    """Raised when a local object key does not exist (mirrors S3 NoSuchKey)."""


class _LocalBody:
    def __init__(self, data: bytes):
        self._stream = io.BytesIO(data)

    def read(self, amt: int = -1) -> bytes:
        return self._stream.read(amt)


class LocalS3Client:
    """Filesystem-backed S3-compatible client for local execution."""

    def __init__(self, root: Optional[Path] = None):
        self.root = (root or get_local_root()).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.mode = "local"

    def _safe_bucket_dir(self, bucket: str) -> Path:
        if not bucket or ".." in bucket or "/" in bucket or "\\" in bucket:
            raise ValueError(f"Invalid bucket name: {bucket!r}")
        return (self.root / bucket).resolve()

    def _object_path(self, bucket: str, key: str) -> Path:
        clean_key = key.lstrip("/").replace("\\", "/")
        if ".." in clean_key.split("/"):
            raise ValueError(f"Invalid object key: {key!r}")
        bucket_dir = self._safe_bucket_dir(bucket)
        target = (bucket_dir / Path(*clean_key.split("/"))).resolve()
        if not str(target).startswith(str(bucket_dir)):
            raise ValueError(f"Key escapes bucket root: {key!r}")
        return target

    def _meta_path(self, obj_path: Path) -> Path:
        return obj_path.with_name(f"{obj_path.name}.__meta__.json")

    def put_object(
        self,
        Bucket: str,
        Key: str,
        Body: bytes | str,
        ContentType: str = "application/octet-stream",
        Metadata: Optional[Dict[str, Any]] = None,
        **_kwargs: Any,
    ) -> Dict[str, Any]:
        payload = Body.encode("utf-8") if isinstance(Body, str) else bytes(Body)
        path = self._object_path(Bucket, Key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

        meta = {
            "bucket": Bucket,
            "key": Key.lstrip("/").replace("\\", "/"),
            "content_type": ContentType,
            "content_length": len(payload),
            "last_modified": datetime.now(timezone.utc).isoformat(),
            "metadata": {str(k): str(v) for k, v in (Metadata or {}).items()},
        }
        self._meta_path(path).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return {"ResponseMetadata": {"HTTPStatusCode": 200}, "ContentLength": len(payload)}

    def get_object(self, Bucket: str, Key: str, **_kwargs: Any) -> Dict[str, Any]:
        path = self._object_path(Bucket, Key)
        if not path.is_file():
            raise LocalObjectNotFoundError(f"NoSuchKey: s3://{Bucket}/{Key}")
        data = path.read_bytes()
        meta_file = self._meta_path(path)
        meta: Dict[str, Any] = {}
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                meta = {}
        stat = path.stat()
        last_mod = meta.get("last_modified") or datetime.fromtimestamp(
            stat.st_mtime, tz=timezone.utc
        ).isoformat()
        return {
            "Body": _LocalBody(data),
            "ContentType": meta.get("content_type", "application/octet-stream"),
            "ContentLength": len(data),
            "Metadata": meta.get("metadata", {}),
            "LastModified": last_mod,
        }

    def head_object(self, Bucket: str, Key: str, **_kwargs: Any) -> Dict[str, Any]:
        obj = self.get_object(Bucket=Bucket, Key=Key)
        obj.pop("Body", None)
        return obj

    def object_exists(self, Bucket: str, Key: str) -> bool:
        try:
            return self._object_path(Bucket, Key).is_file()
        except ValueError:
            return False

    def list_objects_v2(
        self, Bucket: str, Prefix: str = "", **_kwargs: Any
    ) -> Dict[str, Any]:
        bucket_dir = self._safe_bucket_dir(Bucket)
        if not bucket_dir.exists():
            return {"Contents": [], "KeyCount": 0, "IsTruncated": False}
        norm_prefix = Prefix.lstrip("/").replace("\\", "/")
        contents: List[Dict[str, Any]] = []
        for path in sorted(bucket_dir.rglob("*")):
            if not path.is_file() or path.name.endswith(".__meta__.json"):
                continue
            rel_key = path.relative_to(bucket_dir).as_posix()
            if norm_prefix and not rel_key.startswith(norm_prefix):
                continue
            stat = path.stat()
            contents.append(
                {
                    "Key": rel_key,
                    "Size": stat.st_size,
                    "LastModified": datetime.fromtimestamp(
                        stat.st_mtime, tz=timezone.utc
                    ).isoformat(),
                }
            )
        return {
            "Contents": contents,
            "KeyCount": len(contents),
            "IsTruncated": False,
        }

    def delete_object(self, Bucket: str, Key: str, **_kwargs: Any) -> Dict[str, Any]:
        path = self._object_path(Bucket, Key)
        if path.exists():
            path.unlink()
        meta_file = self._meta_path(path)
        if meta_file.exists():
            meta_file.unlink()
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}

    def get_filesystem_path(self, Bucket: str, Key: str) -> Path:
        return self._object_path(Bucket, Key)


_cached_aws_client: Any = None
_cached_local_client: Optional[LocalS3Client] = None


def get_s3_client(mode: Optional[str] = None, local_root: Optional[Path] = None):
    """Return an S3-compatible client for the requested or configured storage mode."""
    global _cached_aws_client, _cached_local_client
    active_mode = (mode or get_storage_mode()).lower()
    if active_mode == "aws":
        import boto3  # Lazy import so local mode works without AWS credentials/config

        if _cached_aws_client is None:
            _cached_aws_client = boto3.client("s3")
        return _cached_aws_client
    if active_mode == "local":
        if local_root is not None:
            return LocalS3Client(root=local_root)
        if _cached_local_client is None or _cached_local_client.root != get_local_root():
            _cached_local_client = LocalS3Client(root=get_local_root())
        return _cached_local_client
    raise ValueError(f"Unsupported storage mode: {active_mode!r}. Use 'local' or 'aws'.")


def check_aws_connectivity() -> Dict[str, Any]:
    """Report AWS credential/configuration availability without raising."""
    bucket = os.getenv("DATA_BUCKET", "")
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or ""
    has_boto3 = False
    has_creds = False
    reason = ""
    try:
        import boto3
        from botocore.exceptions import NoCredentialsError

        has_boto3 = True
        session = boto3.Session()
        creds = session.get_credentials()
        region = region or (session.region_name or "")
        if creds is not None:
            resolved = creds.get_frozen_credentials()
            has_creds = bool(resolved.access_key and resolved.secret_key)
        if not has_creds:
            reason = "AWS credentials not configured locally. Running in Local S3-compatible mode."
        elif not bucket:
            reason = "AWS credentials detected, but DATA_BUCKET is not configured."
        else:
            reason = "AWS credentials and DATA_BUCKET configured."
    except ImportError:
        reason = "boto3 is not installed. Running in Local S3-compatible mode."
    except Exception as exc:
        reason = f"AWS check unavailable ({type(exc).__name__}: {exc}). Using Local mode."

    return {
        "boto3_installed": has_boto3,
        "credentials_configured": has_creds,
        "region": region or None,
        "aws_bucket_configured": bool(bucket),
        "aws_bucket": bucket or None,
        "aws_ready": has_boto3 and has_creds and bool(bucket),
        "message": reason,
    }

"""Shared helpers for the Medallion pipeline Lambda functions and local runner."""
import csv
import hashlib
import io
import json
import logging
import os
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

logger = logging.getLogger()
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))


def utc_now():
    return datetime.now(timezone.utc)


def date_partition(dt=None):
    dt = dt or utc_now()
    return f"year={dt:%Y}/month={dt:%m}/day={dt:%d}"


def safe_filename(name):
    name = str(name or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    name = name.strip("._") or "input"
    return name


def decode_s3_event_key(key):
    # S3 event notification keys are form-url-encoded; '+' represents a space.
    from urllib.parse import unquote_plus

    return unquote_plus(key)


def sha256_hex(payload):
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def clean_str(value):
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def normalize_city(value):
    text = clean_str(value)
    if not text:
        return "Unknown"
    if text.isupper() or text.islower():
        return text.title()
    return text


def detect_dataset_from_filename(filename):
    lower = str(filename or "").lower()
    if "customer" in lower or "client" in lower or "user" in lower:
        return "customers"
    if "sale" in lower or "order" in lower or "transaction" in lower or "txn" in lower:
        return "sales"
    return "sales" if lower.endswith(".csv") else "customers"


def parse_csv_bytes(payload):
    text = payload.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV file has no header row.")
    headers = [str(h).strip() for h in reader.fieldnames if h is not None and str(h).strip()]
    rows = []
    for row in reader:
        # Skip completely empty trailing lines
        cleaned = {
            str(k).strip(): (v.strip() if isinstance(v, str) else v)
            for k, v in row.items()
            if k is not None and str(k).strip()
        }
        if any(v not in (None, "") for v in cleaned.values()):
            rows.append(cleaned)
    return rows, headers


def parse_json_bytes(payload):
    value = json.loads(payload.decode("utf-8-sig"))
    if isinstance(value, dict):
        # Also support a single JSON record or {"records": [...]}
        if isinstance(value.get("records"), list):
            value = value["records"]
        elif isinstance(value.get("data"), list):
            value = value["data"]
        else:
            value = [value]
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise ValueError("JSON input must be an array of objects or an object/records array.")
    return value


def serialize_csv(rows, fieldnames):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: "" if row.get(k) is None else row.get(k, "") for k in fieldnames})
    return buffer.getvalue().encode("utf-8")


def json_bytes(value):
    return json.dumps(value, indent=2, default=str).encode("utf-8")


def put_json(s3, bucket, key, value):
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=json_bytes(value),
        ContentType="application/json; charset=utf-8",
    )


def put_text(s3, bucket, key, value, content_type):
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=value.encode("utf-8"),
        ContentType=content_type,
    )


def get_json(s3, bucket, key):
    raw = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    return json.loads(raw.decode("utf-8-sig"))


def required_env(name, default=None):
    value = os.getenv(name, default)
    if value is None:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def parse_decimal(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        # Remove optional currency symbols or thousands separators cleanly
        normalized = text.replace(",", "").lstrip("$")
        result = Decimal(normalized)
        if not result.is_finite():
            return None
        return result
    except (InvalidOperation, ValueError, TypeError):
        return None


def event_execution_id(event, context):
    return (
        event.get("execution_id")
        or event.get("executionId")
        or getattr(context, "aws_request_id", None)
        or f"local-{int(utc_now().timestamp())}"
    )

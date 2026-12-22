"""Bronze ingestion: copy the original input object into the Bronze layer."""
import mimetypes
from common import (
    date_partition,
    decode_s3_event_key,
    detect_dataset_from_filename,
    event_execution_id,
    parse_csv_bytes,
    parse_json_bytes,
    put_json,
    safe_filename,
    sha256_hex,
    utc_now,
)
from storage import get_s3_client, get_storage_mode

# Lazily populated only when AWS mode or handler executes; kept for test mocking compatibility.
s3 = None


def _get_client():
    return s3 if s3 is not None else get_s3_client()


def _extract_input(event):
    # Direct/manual event format
    if event.get("bucket") and event.get("key"):
        return event["bucket"], decode_s3_event_key(event["key"])

    # EventBridge S3 Object Created event format
    detail = event.get("detail", {})
    bucket = detail.get("bucket", {}).get("name")
    key = detail.get("object", {}).get("key")
    if bucket and key:
        return bucket, decode_s3_event_key(key)

    # Legacy S3 notification format
    records = event.get("Records", [])
    if records:
        record = records[0]
        return (
            record["s3"]["bucket"]["name"],
            decode_s3_event_key(record["s3"]["object"]["key"]),
        )

    raise ValueError("Event must contain bucket/key or an S3 Object Created event.")


def _infer_dataset(filename, payload):
    lower = filename.lower()
    if not (lower.endswith(".csv") or lower.endswith(".json")):
        raise ValueError(f"Unsupported file type for {filename!r}. Only .csv and .json are supported.")

    # Inspect headers/keys when available so misnamed files are routed accurately.
    try:
        if lower.endswith(".csv"):
            _, headers = parse_csv_bytes(payload)
            hset = {h.lower() for h in headers}
            if {"transaction_id", "amount"}.intersection(hset):
                return "sales"
            if {"customer_id", "city"}.issubset(hset) or ("customer_id" in hset and "amount" not in hset):
                return "customers"
        else:
            rows = parse_json_bytes(payload)
            if rows:
                keys = {k.lower() for k in rows[0].keys()}
                if {"transaction_id", "amount"}.intersection(keys):
                    return "sales"
                if "customer_id" in keys:
                    return "customers"
    except Exception:
        # Let Silver perform strict schema/format validation and emit clear errors.
        pass

    return detect_dataset_from_filename(filename)


def _count_raw_records(filename, payload):
    try:
        if filename.lower().endswith(".csv"):
            rows, _ = parse_csv_bytes(payload)
            return len(rows)
        if filename.lower().endswith(".json"):
            rows = parse_json_bytes(payload)
            return len(rows)
    except Exception:
        return None
    return None


def lambda_handler(event, context):
    client = _get_client()
    bucket, source_key = _extract_input(event)
    if not source_key.startswith("incoming/"):
        raise ValueError("Only objects under incoming/ may start this pipeline.")

    execution_id = event_execution_id(event, context)
    now = utc_now()
    filename = safe_filename(source_key)
    partition = date_partition(now)
    bronze_key = f"bronze/{partition}/{filename}"
    metadata_key = f"bronze/{partition}/_metadata/{safe_filename(execution_id)}_{filename}.metadata.json"

    obj = client.get_object(Bucket=bucket, Key=source_key)
    body = obj["Body"].read()
    checksum = sha256_hex(body)
    dataset = _infer_dataset(filename, body)
    raw_record_count = _count_raw_records(filename, body)
    guessed_type, _ = mimetypes.guess_type(filename)
    content_type = obj.get("ContentType") or guessed_type or "application/octet-stream"
    if content_type == "application/octet-stream" and guessed_type:
        content_type = guessed_type

    metadata = {
        "source-key": source_key[:512],
        "source-filename": filename[:256],
        "execution-id": execution_id[:256],
        "ingested-at": now.isoformat(),
        "dataset": dataset,
        "sha256": checksum,
        "storage-mode": get_storage_mode(),
    }

    # Preserve the exact source bytes and content type.
    client.put_object(
        Bucket=bucket,
        Key=bronze_key,
        Body=body,
        ContentType=content_type,
        Metadata=metadata,
    )

    metadata_record = {
        "execution_id": execution_id,
        "bucket": bucket,
        "source_key": source_key,
        "source_filename": filename,
        "bronze_key": bronze_key,
        "dataset": dataset,
        "file_format": filename.rsplit(".", 1)[-1].lower() if "." in filename else "unknown",
        "file_size_bytes": len(body),
        "raw_record_count": raw_record_count,
        "content_type": content_type,
        "sha256": checksum,
        "ingestion_timestamp": now.isoformat(),
        "partition": partition,
        "storage_mode": get_storage_mode(),
    }
    put_json(client, bucket, metadata_key, metadata_record)

    result = {
        "bucket": bucket,
        "source_key": source_key,
        "bronze_key": bronze_key,
        "bronze_metadata_key": metadata_key,
        "filename": filename,
        "file_size_bytes": len(body),
        "raw_record_count": raw_record_count,
        "sha256": checksum,
        "execution_id": execution_id,
        "ingestion_timestamp": now.isoformat(),
        "dataset": dataset,
        "storage_mode": get_storage_mode(),
    }
    return result

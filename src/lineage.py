"""Write success/failure lineage records to S3 or local S3-compatible storage."""
from common import date_partition, event_execution_id, put_json, safe_filename, utc_now
from storage import get_s3_client, get_storage_mode

# Lazily populated; kept for test mocking compatibility.
s3 = None


def _get_client():
    return s3 if s3 is not None else get_s3_client()


def lambda_handler(event, context):
    client = _get_client()
    bucket = event.get("bucket")
    if not bucket:
        raise ValueError("Lineage event must include bucket.")

    now = utc_now()
    execution_id = event_execution_id(event, context)
    safe_exec = safe_filename(execution_id)
    status = event.get("status", "SUCCESS")

    record = {
        "execution_id": execution_id,
        "status": status,
        "timestamp_utc": now.isoformat(),
        "storage_mode": event.get("storage_mode") or get_storage_mode(),
        "source_key": event.get("source_key"),
        "source_filename": event.get("filename") or (
            event.get("source_key", "").rsplit("/", 1)[-1] if event.get("source_key") else None
        ),
        "bronze_key": event.get("bronze_key"),
        "bronze_metadata_key": event.get("bronze_metadata_key"),
        "silver_key": event.get("silver_key"),
        "silver_partition": event.get("silver_partition"),
        "date_partition_count": event.get("date_partition_count"),
        "rejected_key": event.get("rejected_key"),
        "duplicates_key": event.get("duplicates_key"),
        "kpi_summary_key": event.get("kpi_summary_key"),
        "dashboard_key": event.get("dashboard_key"),
        "executive_report_key": event.get("executive_report_key"),
        "dataset": event.get("dataset"),
        "file_size_bytes": event.get("file_size_bytes"),
        "sha256": event.get("sha256"),
        "ingestion_timestamp": event.get("ingestion_timestamp"),
        "silver_processed_at": event.get("silver_processed_at"),
        "gold_processed_at": event.get("gold_processed_at"),
        "input_record_count": event.get("input_record_count"),
        "valid_record_count": event.get("valid_record_count"),
        "rejected_record_count": event.get("rejected_record_count"),
        "duplicate_record_count": event.get("duplicate_record_count"),
        "missing_value_ratio": event.get("missing_value_ratio"),
        "error": event.get("error"),
    }

    key = f"lineage/{date_partition(now)}/{safe_exec}.json"
    put_json(client, bucket, key, record)
    return {"status": status, "lineage_key": key, "execution_id": execution_id}

"""Local/AWS pipeline orchestrator and data lake query helpers for the dashboard.

Executes the exact same Bronze -> Silver -> Gold -> Lineage Lambda handlers as AWS Step Functions,
using either LocalS3Client (local mode) or real boto3 S3 (aws mode).
"""
from __future__ import annotations

import csv
import io
import json
import mimetypes
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import bronze
import gold
import lineage
import silver
from common import get_json, parse_csv_bytes, parse_json_bytes, safe_filename, utc_now
from storage import (
    PROJECT_ROOT,
    check_aws_connectivity,
    get_default_bucket,
    get_local_root,
    get_s3_client,
    get_storage_mode,
)

SAMPLE_DATA_DIR = PROJECT_ROOT / "sample_data"


def _make_execution_id(prefix: str = "exec") -> str:
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    short = uuid.uuid4().hex[:8]
    return f"{prefix}-{stamp}-{short}"


def _list_all_objects(client, bucket: str, prefix: str = "") -> List[Dict[str, Any]]:
    resp = client.list_objects_v2(Bucket=bucket, Prefix=prefix)
    return resp.get("Contents", [])


def _read_csv_objects(client, bucket: str, key: str) -> List[Dict[str, Any]]:
    raw = client.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(raw)))


def upload_bytes_to_incoming(
    filename: str,
    payload: bytes,
    content_type: Optional[str] = None,
    bucket: Optional[str] = None,
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    active_mode = mode or get_storage_mode()
    target_bucket = bucket or get_default_bucket(active_mode)
    client = get_s3_client(active_mode)
    safe_name = safe_filename(filename)
    key = f"incoming/{safe_name}"
    guessed, _ = mimetypes.guess_type(safe_name)
    ctype = content_type or guessed or "application/octet-stream"
    client.put_object(Bucket=target_bucket, Key=key, Body=payload, ContentType=ctype)
    return {"bucket": target_bucket, "key": key, "filename": safe_name, "size": len(payload), "storage_mode": active_mode}


def run_pipeline_for_key(
    source_key: str,
    bucket: Optional[str] = None,
    execution_id: Optional[str] = None,
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Run Bronze -> Silver -> Gold -> Lineage end-to-end with failure lineage capture."""
    active_mode = mode or get_storage_mode()
    target_bucket = bucket or get_default_bucket(active_mode)
    exec_id = execution_id or _make_execution_id("medallion")

    # Point handlers at the right client (never swallows exceptions).
    client = get_s3_client(active_mode)
    old_clients = (bronze.s3, silver.s3, gold.s3, lineage.s3)
    bronze.s3 = silver.s3 = gold.s3 = lineage.s3 = client
    try:
        bronze_event = {"bucket": target_bucket, "key": source_key, "execution_id": exec_id}
        bronze_result = bronze.lambda_handler(bronze_event, None)

        silver_event = {
            "bucket": bronze_result["bucket"],
            "bronze_key": bronze_result["bronze_key"],
            "bronze_metadata_key": bronze_result.get("bronze_metadata_key"),
            "filename": bronze_result["filename"],
            "execution_id": bronze_result["execution_id"],
            "source_key": bronze_result["source_key"],
            "file_size_bytes": bronze_result.get("file_size_bytes"),
            "sha256": bronze_result.get("sha256"),
            "ingestion_timestamp": bronze_result.get("ingestion_timestamp"),
            "dataset": bronze_result.get("dataset"),
            "storage_mode": active_mode,
        }
        silver_result = silver.lambda_handler(silver_event, None)

        gold_result = gold.lambda_handler(silver_result, None)

        lineage_event = {
            **gold_result,
            "status": "SUCCESS",
        }
        lineage_result = lineage.lambda_handler(lineage_event, None)

        return {
            "status": "SUCCESS",
            "storage_mode": active_mode,
            "execution_id": exec_id,
            "bronze": bronze_result,
            "silver": silver_result,
            "gold": gold_result,
            "lineage": lineage_result,
        }
    except Exception as exc:
        failure_payload = {
            "bucket": target_bucket,
            "execution_id": exec_id,
            "status": "FAILED",
            "storage_mode": active_mode,
            "source_key": source_key,
            "error": {"type": type(exc).__name__, "message": str(exc)},
        }
        lineage_result = None
        try:
            lineage_result = lineage.lambda_handler(failure_payload, None)
        except Exception:
            pass
        return {
            "status": "FAILED",
            "storage_mode": active_mode,
            "execution_id": exec_id,
            "source_key": source_key,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "lineage": lineage_result,
        }
    finally:
        bronze.s3, silver.s3, gold.s3, lineage.s3 = old_clients


def seed_and_run_sample_data(bucket: Optional[str] = None, mode: Optional[str] = None) -> List[Dict[str, Any]]:
    """Ingest sample_data/customers.json and sample_data/sales.csv if they exist."""
    results = []
    for filename in ("customers.json", "sales.csv"):
        path = SAMPLE_DATA_DIR / filename
        if path.is_file():
            uploaded = upload_bytes_to_incoming(
                filename=filename,
                payload=path.read_bytes(),
                bucket=bucket,
                mode=mode,
            )
            results.append(run_pipeline_for_key(uploaded["key"], bucket=uploaded["bucket"], mode=mode))
    return results


def ensure_initial_data(bucket: Optional[str] = None, mode: Optional[str] = None) -> None:
    """Run sample data once if the local data lake has no lineage records yet."""
    active_mode = mode or get_storage_mode()
    if active_mode != "local":
        return
    target_bucket = bucket or get_default_bucket(active_mode)
    client = get_s3_client(active_mode)
    existing = _list_all_objects(client, target_bucket, prefix="lineage/")
    if not existing:
        seed_and_run_sample_data(bucket=target_bucket, mode=active_mode)


def get_system_status(bucket: Optional[str] = None, mode: Optional[str] = None) -> Dict[str, Any]:
    active_mode = mode or get_storage_mode()
    target_bucket = bucket or get_default_bucket(active_mode)
    aws_info = check_aws_connectivity()
    return {
        "storage_mode": active_mode,
        "bucket": target_bucket,
        "local_datalake_root": str(get_local_root()) if active_mode == "local" else None,
        "aws": aws_info,
        "sample_files": [p.name for p in sorted(SAMPLE_DATA_DIR.glob("*")) if p.is_file() and p.suffix.lower() in {".csv", ".json"}],
    }


def load_lineage_records(bucket: Optional[str] = None, mode: Optional[str] = None) -> List[Dict[str, Any]]:
    active_mode = mode or get_storage_mode()
    target_bucket = bucket or get_default_bucket(active_mode)
    client = get_s3_client(active_mode)
    records = []
    for obj in _list_all_objects(client, target_bucket, prefix="lineage/"):
        if not obj["Key"].endswith(".json"):
            continue
        try:
            rec = get_json(client, target_bucket, obj["Key"])
            rec["lineage_key"] = obj["Key"]
            records.append(rec)
        except Exception as exc:
            records.append({"lineage_key": obj["Key"], "status": "CORRUPT", "error": str(exc)})
    records.sort(key=lambda r: r.get("timestamp_utc") or "", reverse=True)
    return records


def _latest_silver_key_by_dataset(lineage_records: List[Dict[str, Any]], dataset: str) -> Optional[str]:
    for rec in lineage_records:
        if rec.get("status") == "SUCCESS" and rec.get("dataset") == dataset and rec.get("silver_key"):
            return rec["silver_key"]
    return None


def _all_latest_silver_keys_by_dataset(client, bucket: str, dataset: str) -> List[str]:
    """Return latest Silver file per distinct filename within a dataset (excluding by_date partitions)."""
    objs = _list_all_objects(client, bucket, prefix=f"silver/{dataset}/")
    by_name: Dict[str, Dict[str, Any]] = {}
    for obj in objs:
        key = obj["Key"]
        if not key.endswith(".csv") or "/by_date/" in key:
            continue
        name = key.rsplit("/", 1)[-1]
        prev = by_name.get(name)
        if prev is None or obj["LastModified"] >= prev["LastModified"]:
            by_name[name] = obj
    return [v["Key"] for v in sorted(by_name.values(), key=lambda x: x["LastModified"], reverse=True)]


def _load_bronze_objects(client, bucket: str, lineage_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    meta_by_bronze_key: Dict[str, Dict[str, Any]] = {}
    for obj in _list_all_objects(client, bucket, prefix="bronze/"):
        key = obj["Key"]
        if key.endswith(".metadata.json"):
            try:
                m = get_json(client, bucket, key)
                m["metadata_key"] = key
                bkey = m.get("bronze_key")
                if bkey:
                    prev = meta_by_bronze_key.get(bkey)
                    if not prev or (m.get("ingestion_timestamp", "") >= prev.get("ingestion_timestamp", "")):
                        meta_by_bronze_key[bkey] = m
            except Exception:
                continue

    results = []
    for obj in _list_all_objects(client, bucket, prefix="bronze/"):
        key = obj["Key"]
        if "/_metadata/" in key:
            continue
        meta = meta_by_bronze_key.get(key, {})
        matching_lineage = next((r for r in lineage_records if r.get("bronze_key") == key), None)
        filename = meta.get("source_filename") or key.rsplit("/", 1)[-1]
        results.append(
            {
                "bronze_key": key,
                "filename": filename,
                "source_key": meta.get("source_key") or (matching_lineage or {}).get("source_key"),
                "dataset": meta.get("dataset") or (matching_lineage or {}).get("dataset") or "unknown",
                "file_format": meta.get("file_format") or (filename.rsplit(".", 1)[-1].lower() if "." in filename else "unknown"),
                "file_size_bytes": obj["Size"],
                "raw_record_count": meta["raw_record_count"] if meta.get("raw_record_count") is not None else (matching_lineage or {}).get("input_record_count"),
                "execution_id": meta.get("execution_id") or (matching_lineage or {}).get("execution_id"),
                "ingestion_timestamp": meta.get("ingestion_timestamp") or obj["LastModified"],
                "sha256": meta.get("sha256") or (matching_lineage or {}).get("sha256"),
                "partition": meta.get("partition"),
                "status": (matching_lineage or {}).get("status", "STORED"),
            }
        )
    results.sort(key=lambda x: x.get("ingestion_timestamp") or "", reverse=True)
    return results


def _load_rejected_and_duplicates(client, bucket: str) -> Dict[str, List[Dict[str, Any]]]:
    rejected: List[Dict[str, Any]] = []
    duplicates: List[Dict[str, Any]] = []
    for obj in _list_all_objects(client, bucket, prefix="rejected/"):
        key = obj["Key"]
        if key.endswith(".rejected.json"):
            try:
                rows = get_json(client, bucket, key)
                for row in rows:
                    row["rejected_key"] = key
                    rejected.append(row)
            except Exception:
                continue
        elif key.endswith(".duplicates.json"):
            try:
                rows = get_json(client, bucket, key)
                for row in rows:
                    row["duplicates_key"] = key
                    duplicates.append(row)
            except Exception:
                continue
    rejected.sort(key=lambda r: (r.get("detected_at") or "", r.get("row_number") or 0), reverse=True)
    duplicates.sort(key=lambda r: (r.get("detected_at") or "", r.get("row_number") or 0), reverse=True)
    return {"rejected": rejected, "duplicates": duplicates}


def _load_silver_partitions(client, bucket: str) -> List[Dict[str, Any]]:
    partitions = []
    for obj in _list_all_objects(client, bucket, prefix="silver/"):
        key = obj["Key"]
        if not key.endswith(".csv"):
            continue
        is_by_date = "/by_date/" in key
        parts = key.split("/")
        dataset = parts[1] if len(parts) > 1 else "unknown"
        date_str = None
        if "year=" in key and "month=" in key and "day=" in key:
            y = next((p.split("=")[1] for p in parts if p.startswith("year=")), "")
            m = next((p.split("=")[1] for p in parts if p.startswith("month=")), "")
            d = next((p.split("=")[1] for p in parts if p.startswith("day=")), "")
            if y and m and d:
                date_str = f"{y}-{m}-{d}"
        row_count = 0
        try:
            raw = client.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8-sig")
            row_count = max(0, sum(1 for line in raw.splitlines() if line.strip()) - 1)
        except Exception:
            pass
        partitions.append(
            {
                "key": key,
                "dataset": dataset,
                "partition_type": "business_date" if is_by_date else "ingestion_date",
                "date": date_str,
                "size_bytes": obj["Size"],
                "record_count": row_count,
                "last_modified": obj["LastModified"],
            }
        )
    partitions.sort(key=lambda p: (p["partition_type"] != "business_date", p.get("date") or ""), reverse=True)
    return partitions


def get_dashboard_snapshot(bucket: Optional[str] = None, mode: Optional[str] = None) -> Dict[str, Any]:
    """Assemble full structured data for all 6 dashboard tabs strictly from lake layers."""
    active_mode = mode or get_storage_mode()
    target_bucket = bucket or get_default_bucket(active_mode)
    client = get_s3_client(active_mode)

    lineage_records = load_lineage_records(bucket=target_bucket, mode=active_mode)
    bronze_objects = _load_bronze_objects(client, target_bucket, lineage_records)
    reject_bundle = _load_rejected_and_duplicates(client, target_bucket)
    silver_partitions = _load_silver_partitions(client, target_bucket)

    # Read latest Silver sales & customer files (latest per distinct source filename, preferring latest run)
    latest_sales_key = _latest_silver_key_by_dataset(lineage_records, "sales")
    latest_customers_key = _latest_silver_key_by_dataset(lineage_records, "customers")

    sales_rows: List[Dict[str, Any]] = []
    customer_rows: List[Dict[str, Any]] = []

    if latest_sales_key:
        try:
            sales_rows = _read_csv_objects(client, target_bucket, latest_sales_key)
        except Exception:
            sales_rows = []
    if latest_customers_key:
        try:
            customer_rows = _read_csv_objects(client, target_bucket, latest_customers_key)
        except Exception:
            customer_rows = []

    # Gold KPIs strictly computed from Silver records!
    sales_kpis = gold.compute_sales_kpis(sales_rows, customer_rows)
    customer_kpis = gold.compute_customer_kpis(customer_rows)

    # Latest execution metrics per dataset for accurate reconciliation
    latest_by_dataset: Dict[str, Dict[str, Any]] = {}
    for rec in lineage_records:
        ds = rec.get("dataset")
        if ds and rec.get("status") == "SUCCESS" and ds not in latest_by_dataset:
            latest_by_dataset[ds] = rec

    total_input = sum((r.get("input_record_count") or 0) for r in latest_by_dataset.values())
    total_valid = sum((r.get("valid_record_count") or 0) for r in latest_by_dataset.values())
    total_rejected = sum((r.get("rejected_record_count") or 0) for r in latest_by_dataset.values())
    total_duplicates = sum((r.get("duplicate_record_count") or 0) for r in latest_by_dataset.values())

    gold_objects = [
        {"key": obj["Key"], "size_bytes": obj["Size"], "last_modified": obj["LastModified"], "filename": obj["Key"].rsplit("/", 1)[-1]}
        for obj in _list_all_objects(client, target_bucket, prefix="gold/")
    ]
    gold_objects.sort(key=lambda x: x["last_modified"], reverse=True)

    # Filter rejected/duplicates to latest runs (without falsely falling back if latest run is clean)
    latest_run_ids = {r.get("execution_id") for r in latest_by_dataset.values() if r.get("execution_id")}
    if latest_run_ids:
        active_rejected = [r for r in reject_bundle["rejected"] if r.get("execution_id") in latest_run_ids]
        active_duplicates = [r for r in reject_bundle["duplicates"] if r.get("execution_id") in latest_run_ids]
    else:
        active_rejected = reject_bundle["rejected"]
        active_duplicates = reject_bundle["duplicates"]

    consolidated_kpis = {
        "generated_at": utc_now().isoformat(),
        "dataset_processed": "consolidated",
        **sales_kpis,
        **customer_kpis,
    }
    exec_report = gold._build_executive_report(
        consolidated_kpis,
        {
            "execution_id": lineage_records[0].get("execution_id") if lineage_records else None,
            "source_key": latest_sales_key,
            "bronze_key": (latest_by_dataset.get("sales") or {}).get("bronze_key"),
            "silver_key": latest_sales_key,
            "kpi_summary_key": (latest_by_dataset.get("sales") or {}).get("kpi_summary_key"),
            "input_record_count": total_input,
            "valid_record_count": total_valid,
            "rejected_record_count": total_rejected,
            "duplicate_record_count": total_duplicates,
        },
    )

    return {
        "system": get_system_status(bucket=target_bucket, mode=active_mode),
        "summary": {
            "total_executions": len(lineage_records),
            "successful_executions": sum(1 for r in lineage_records if r.get("status") == "SUCCESS"),
            "failed_executions": sum(1 for r in lineage_records if r.get("status") == "FAILED"),
            "latest_input_records": total_input,
            "latest_valid_records": total_valid,
            "latest_rejected_records": total_rejected,
            "latest_duplicate_records": total_duplicates,
            "data_quality_rate": round((total_valid / total_input * 100.0) if total_input else 0.0, 2),
            "latest_by_dataset": latest_by_dataset,
            "latest_status": lineage_records[0].get("status") if lineage_records else "IDLE",
            "latest_run_time": lineage_records[0].get("timestamp_utc") if lineage_records else None,
        },
        "bronze": {
            "object_count": len(bronze_objects),
            "objects": bronze_objects,
        },
        "silver": {
            "latest_sales_key": latest_sales_key,
            "latest_customers_key": latest_customers_key,
            "sales_count": len(sales_rows),
            "customers_count": len(customer_rows),
            "sales_records": sales_rows,
            "customer_records": customer_rows,
            "partitions": silver_partitions,
            "business_date_partition_count": sum(1 for p in silver_partitions if p["partition_type"] == "business_date"),
        },
        "gold": {
            "kpis": consolidated_kpis,
            "executive_report": exec_report,
            "artifacts": gold_objects,
        },
        "lineage": {
            "records": lineage_records,
        },
        "rejected": {
            "records": reject_bundle["rejected"],
            "active_records": active_rejected,
            "duplicates": reject_bundle["duplicates"],
            "active_duplicates": active_duplicates,
            "total_rejected_rows": len(reject_bundle["rejected"]),
            "total_duplicate_rows": len(reject_bundle["duplicates"]),
        },
    }


def preview_object(key: str, limit: int = 100, bucket: Optional[str] = None, mode: Optional[str] = None) -> Dict[str, Any]:
    """Read and parse a stored CSV/JSON object for formatted table preview."""
    active_mode = mode or get_storage_mode()
    target_bucket = bucket or get_default_bucket(active_mode)
    client = get_s3_client(active_mode)
    obj = client.get_object(Bucket=target_bucket, Key=key)
    raw = obj["Body"].read()
    lower = key.lower()
    if lower.endswith(".csv"):
        rows, headers = parse_csv_bytes(raw)
        return {"key": key, "format": "csv", "headers": headers, "total_rows": len(rows), "rows": rows[:limit], "metadata": obj.get("Metadata", {})}
    if lower.endswith(".json"):
        data = json.loads(raw.decode("utf-8-sig"))
        if isinstance(data, list) and all(isinstance(x, dict) for x in data):
            headers = list(dict.fromkeys(k for r in data for k in r.keys()))
            return {"key": key, "format": "json", "headers": headers, "total_rows": len(data), "rows": data[:limit], "metadata": obj.get("Metadata", {})}
        return {"key": key, "format": "json_object", "data": data, "metadata": obj.get("Metadata", {})}
    return {"key": key, "format": "text", "text": raw.decode("utf-8", errors="replace")[:10000], "metadata": obj.get("Metadata", {})}

"""Silver transformation: schema validation, normalization, deduplication and rejects."""
import os
from collections import defaultdict
from datetime import date
from common import (
    clean_str,
    date_partition,
    normalize_city,
    parse_csv_bytes,
    parse_decimal,
    parse_json_bytes,
    put_json,
    safe_filename,
    serialize_csv,
    utc_now,
)
from storage import get_s3_client

# Lazily populated; kept for test mocking compatibility.
s3 = None
MISSING_THRESHOLD = float(os.getenv("MISSING_VALUE_THRESHOLD", "0.20"))

SALES_REQUIRED = ["transaction_id", "customer", "amount", "date"]
SALES_OPTIONAL = ["category", "city", "payment_method"]
CUSTOMER_REQUIRED = ["customer_id", "customer"]
CUSTOMER_OPTIONAL = ["city", "email", "segment", "signup_date"]


def _get_client():
    return s3 if s3 is not None else get_s3_client()


def _validate_missing_threshold(rows, required_fields):
    if not rows:
        raise ValueError("Input file contains no data records.")
    total_cells = len(rows) * len(required_fields)
    missing_cells = sum(
        1
        for row in rows
        for field in required_fields
        if row.get(field) is None or str(row.get(field)).strip() == ""
    )
    ratio = missing_cells / total_cells if total_cells else 0
    if ratio > MISSING_THRESHOLD:
        raise ValueError(
            f"Missing-value ratio {ratio:.1%} exceeds configured threshold "
            f"{MISSING_THRESHOLD:.1%}."
        )
    return ratio


def _normalize_sales_detailed(rows, start_row=2):
    cleaned, rejected, duplicate_records, seen = [], [], [], set()
    for index, row in enumerate(rows, start=start_row):
        tx_id = clean_str(row.get("transaction_id"))
        customer = clean_str(row.get("customer"))
        amount_raw = "" if row.get("amount") is None else str(row.get("amount")).strip()
        date_raw = clean_str(row.get("date"))
        category = clean_str(row.get("category")) or "General"
        city = normalize_city(row.get("city")) if row.get("city") is not None and clean_str(row.get("city")) else ""
        payment_method = clean_str(row.get("payment_method")) or "Standard"

        errors = []
        if not tx_id:
            errors.append("missing transaction_id")
        if not customer:
            errors.append("missing customer")
        amount = parse_decimal(amount_raw)
        if amount is None:
            errors.append("amount must be a valid number")
        elif amount < 0:
            errors.append("amount must be a non-negative number")
        try:
            parsed_date = date.fromisoformat(date_raw)
            iso_date = parsed_date.isoformat()
        except (ValueError, TypeError):
            iso_date = date_raw
            errors.append("date must use YYYY-MM-DD")

        if errors:
            rejected.append(
                {
                    "row_number": index,
                    "record": row,
                    "errors": errors,
                }
            )
            continue

        if tx_id in seen:
            duplicate_records.append(
                {
                    "row_number": index,
                    "key": tx_id,
                    "record": row,
                    "reason": f"duplicate transaction_id ({tx_id})",
                }
            )
            continue

        seen.add(tx_id)
        item = {
            "transaction_id": tx_id,
            "customer": customer,
            "amount": format(amount.quantize(parse_decimal("0.01")), "f"),
            "date": iso_date,
        }
        if any(k in row for k in ("category",)):
            item["category"] = category
        if any(k in row for k in ("city",)):
            item["city"] = city or "Unknown"
        if any(k in row for k in ("payment_method",)):
            item["payment_method"] = payment_method
        cleaned.append(item)
    return cleaned, rejected, duplicate_records


def _normalize_sales(rows):
    """Backward-compatible helper returning (cleaned, rejected, duplicate_count)."""
    cleaned, rejected, duplicate_records = _normalize_sales_detailed(rows)
    return cleaned, rejected, len(duplicate_records)


def _normalize_customers_detailed(rows, start_row=1):
    cleaned, rejected, duplicate_records, seen = [], [], [], set()
    for index, row in enumerate(rows, start=start_row):
        customer_id = clean_str(row.get("customer_id"))
        customer = clean_str(row.get("customer"))
        city = normalize_city(row.get("city"))
        email = clean_str(row.get("email")).lower()
        segment = clean_str(row.get("segment")) or "Standard"
        signup_date = clean_str(row.get("signup_date"))

        errors = []
        if not customer_id:
            errors.append("missing customer_id")
        if not customer:
            errors.append("missing customer")
        if email and ("@" not in email or "." not in email.split("@")[-1]):
            errors.append("invalid email format")
        if signup_date:
            try:
                signup_date = date.fromisoformat(signup_date).isoformat()
            except (ValueError, TypeError):
                errors.append("signup_date must use YYYY-MM-DD")

        if errors:
            rejected.append(
                {
                    "row_number": index,
                    "record": row,
                    "errors": errors,
                }
            )
            continue

        if customer_id in seen:
            duplicate_records.append(
                {
                    "row_number": index,
                    "key": customer_id,
                    "record": row,
                    "reason": f"duplicate customer_id ({customer_id})",
                }
            )
            continue

        seen.add(customer_id)
        item = {
            "customer_id": customer_id,
            "customer": customer,
            "city": city,
        }
        if any(k in row for k in ("email",)):
            item["email"] = email
        if any(k in row for k in ("segment",)):
            item["segment"] = segment
        if any(k in row for k in ("signup_date",)):
            item["signup_date"] = signup_date
        cleaned.append(item)
    return cleaned, rejected, duplicate_records


def _normalize_customers(rows):
    """Backward-compatible helper returning (cleaned, rejected, duplicate_count)."""
    cleaned, rejected, duplicate_records = _normalize_customers_detailed(rows)
    return cleaned, rejected, len(duplicate_records)


def _detect_dataset(event, filename, headers):
    hint = str(event.get("dataset") or "").lower()
    if hint in {"sales", "customers"}:
        # Double-check against actual schema in case caller provided a generic hint
        hset = {h.lower() for h in headers}
        if hint == "sales" and "customer_id" in hset and "transaction_id" not in hset:
            return "customers"
        if hint == "customers" and "transaction_id" in hset and "customer_id" not in hset:
            return "sales"
        return hint
    hset = {h.lower() for h in headers}
    if "transaction_id" in hset or "amount" in hset:
        return "sales"
    if "customer_id" in hset:
        return "customers"
    return "sales" if filename.lower().endswith(".csv") else "customers"


def _write_sales_date_partitions(client, bucket, cleaned_rows, output_fields, source_stem):
    """Write business-date partitioned Silver files (silver/sales/by_date/year=.../month=.../day=...)."""
    grouped = defaultdict(list)
    for row in cleaned_rows:
        grouped[row["date"]].append(row)

    partition_keys = []
    for biz_date in sorted(grouped.keys()):
        try:
            d = date.fromisoformat(biz_date)
            part = f"year={d:%Y}/month={d:%m}/day={d:%d}"
        except ValueError:
            continue
        key = f"silver/sales/by_date/{part}/{source_stem}.csv"
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=serialize_csv(grouped[biz_date], output_fields),
            ContentType="text/csv; charset=utf-8",
        )
        partition_keys.append({"date": biz_date, "partition": part, "key": key, "record_count": len(grouped[biz_date])})
    return partition_keys


def lambda_handler(event, context):
    client = _get_client()
    bucket = event["bucket"]
    bronze_key = event["bronze_key"]
    filename = event["filename"]
    execution_id = event["execution_id"]

    obj = client.get_object(Bucket=bucket, Key=bronze_key)
    payload = obj["Body"].read()
    lower = filename.lower()

    if lower.endswith(".csv"):
        rows, headers = parse_csv_bytes(payload)
        start_row = 2
    elif lower.endswith(".json"):
        rows = parse_json_bytes(payload)
        headers = list({k for r in rows for k in r.keys()})
        start_row = 1
    else:
        raise ValueError("Unsupported file type. Only .csv and .json are supported.")

    dataset = _detect_dataset(event, filename, headers)

    if dataset == "sales":
        # Validate schema headers BEFORE missing-value ratio so schema errors report accurately.
        missing_headers = sorted(set(SALES_REQUIRED) - set(headers))
        if missing_headers:
            raise ValueError(f"Sales input is missing required columns: {missing_headers}")
        missing_ratio = _validate_missing_threshold(rows, SALES_REQUIRED)
        cleaned, rejected, duplicate_records = _normalize_sales_detailed(rows, start_row=start_row)
        output_fields = list(SALES_REQUIRED)
        for opt in SALES_OPTIONAL:
            if any(opt in r for r in rows):
                output_fields.append(opt)
    elif dataset == "customers":
        if rows:
            missing_headers = sorted(set(CUSTOMER_REQUIRED) - set(headers))
            if missing_headers:
                raise ValueError(f"Customers input is missing required columns: {missing_headers}")
        missing_ratio = _validate_missing_threshold(rows, CUSTOMER_REQUIRED)
        cleaned, rejected, duplicate_records = _normalize_customers_detailed(rows, start_row=start_row)
        output_fields = ["customer_id", "customer", "city"]
        for opt in CUSTOMER_OPTIONAL:
            if opt != "city" and any(opt in r for r in rows):
                output_fields.append(opt)
    else:
        raise ValueError(f"Unsupported dataset: {dataset}")

    now = utc_now()
    partition = date_partition(now)
    source_stem = safe_filename(filename.rsplit(".", 1)[0])
    silver_key = f"silver/{dataset}/{partition}/{source_stem}.csv"
    rejected_key = f"rejected/{dataset}/{partition}/{source_stem}.rejected.json"
    duplicates_key = f"rejected/{dataset}/{partition}/{source_stem}.duplicates.json"

    client.put_object(
        Bucket=bucket,
        Key=silver_key,
        Body=serialize_csv(cleaned, output_fields),
        ContentType="text/csv; charset=utf-8",
    )

    # Always enrich rejected records with audit metadata for lineage & UI filtering.
    enriched_rejected = [
        {
            **entry,
            "execution_id": execution_id,
            "dataset": dataset,
            "source_file": filename,
            "bronze_key": bronze_key,
            "detected_at": now.isoformat(),
        }
        for entry in rejected
    ]
    if enriched_rejected:
        put_json(client, bucket, rejected_key, enriched_rejected)

    if duplicate_records:
        enriched_duplicates = [
            {
                **entry,
                "execution_id": execution_id,
                "dataset": dataset,
                "source_file": filename,
                "bronze_key": bronze_key,
                "detected_at": now.isoformat(),
            }
            for entry in duplicate_records
        ]
        put_json(client, bucket, duplicates_key, enriched_duplicates)

    date_partitions = []
    if dataset == "sales" and cleaned:
        date_partitions = _write_sales_date_partitions(
            client, bucket, cleaned, output_fields, source_stem
        )

    result = {
        **event,
        "dataset": dataset,
        "silver_key": silver_key,
        "silver_partition": partition,
        "silver_columns": output_fields,
        "rejected_key": rejected_key if enriched_rejected else None,
        "duplicates_key": duplicates_key if duplicate_records else None,
        "date_partition_count": len(date_partitions),
        "input_record_count": len(rows),
        "valid_record_count": len(cleaned),
        "rejected_record_count": len(rejected),
        "duplicate_record_count": len(duplicate_records),
        "missing_value_ratio": round(missing_ratio, 4),
        "silver_processed_at": now.isoformat(),
    }
    return result

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from common import parse_csv_bytes, parse_decimal, parse_json_bytes, serialize_csv
from gold import compute_customer_kpis, compute_sales_kpis
from pipeline_runner import (
    get_dashboard_snapshot,
    run_pipeline_for_key,
    upload_bytes_to_incoming,
)
from silver import _normalize_customers, _normalize_sales, _validate_missing_threshold
from storage import LocalS3Client, check_aws_connectivity, get_storage_mode


class PipelineUnitTests(unittest.TestCase):
    def test_parse_csv(self):
        rows, headers = parse_csv_bytes(
            b"transaction_id,customer,amount,date\n1,Ravi,10,2026-12-01\n"
        )
        self.assertEqual(headers[0], "transaction_id")
        self.assertEqual(rows[0]["customer"], "Ravi")

    def test_parse_json_array(self):
        rows = parse_json_bytes(b'[{"customer_id":1,"customer":"Ravi"}]')
        self.assertEqual(len(rows), 1)

    def test_parse_json_records_object(self):
        rows = parse_json_bytes(b'{"records":[{"customer_id":1,"customer":"Ravi"}]}')
        self.assertEqual(len(rows), 1)

    def test_decimal(self):
        self.assertEqual(parse_decimal("12.50"), Decimal("12.50"))
        self.assertEqual(parse_decimal("$1,234.50"), Decimal("1234.50"))
        self.assertIsNone(parse_decimal("abc"))
        self.assertIsNone(parse_decimal("NaN"))
        self.assertIsNone(parse_decimal("Infinity"))

    def test_sales_dedup_and_reject(self):
        rows = [
            {"transaction_id": "1", "customer": "Ravi", "amount": "10", "date": "2026-12-01"},
            {"transaction_id": "1", "customer": "Ravi", "amount": "10", "date": "2026-12-01"},
            {"transaction_id": "2", "customer": "A", "amount": "bad", "date": "2026-12-01"},
            {"transaction_id": "3", "customer": "B", "amount": "-5", "date": "2026-12-01"},
            {"transaction_id": "4", "customer": None, "amount": "20", "date": "2026-12-01"},
            {"transaction_id": "5", "customer": "C", "amount": "20", "date": "2026-13-40"},
        ]
        clean, rejected, duplicates = _normalize_sales(rows)
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0]["amount"], "10.00")
        self.assertEqual(len(rejected), 4)
        self.assertEqual(duplicates, 1)

    def test_customer_missing_city_default_and_dedup(self):
        clean, rejected, duplicates = _normalize_customers([
            {"customer_id": "C1", "customer": "  Ravi   Kumar ", "city": ""},
            {"customer_id": "C1", "customer": "Ravi Kumar", "city": "hyderabad"},
            {"customer_id": "C2", "customer": "Priya", "city": "hyderabad", "email": "invalid-email"},
        ])
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0]["customer"], "Ravi Kumar")
        self.assertEqual(clean[0]["city"], "Unknown")
        self.assertEqual(len(rejected), 1)
        self.assertEqual(duplicates, 1)

    def test_missing_threshold(self):
        rows = [{"a": "x", "b": "y"}, {"a": "", "b": "z"}]
        with self.assertRaises(ValueError):
            _validate_missing_threshold(rows, ["a", "b"])

    def test_csv_serialization(self):
        data = serialize_csv([{"a": "1", "b": "2"}], ["a", "b"])
        self.assertIn(b"a,b", data)

    def test_gold_kpi_exact_math(self):
        sales = [
            {"transaction_id": "T1", "customer": "Ravi", "amount": "100.50", "date": "2026-12-01", "category": "Tech"},
            {"transaction_id": "T2", "customer": "Ravi", "amount": "49.50", "date": "2026-12-01", "category": "Books"},
            {"transaction_id": "T3", "customer": "Priya", "amount": "200.00", "date": "2026-12-02", "category": "Tech"},
        ]
        customers = [
            {"customer_id": "C1", "customer": "Ravi", "city": "Hyderabad", "segment": "Premium"},
            {"customer_id": "C2", "customer": "Priya", "city": "Chennai", "segment": "Enterprise"},
        ]
        sk = compute_sales_kpis(sales, customers)
        ck = compute_customer_kpis(customers)
        self.assertEqual(sk["total_revenue"], 350.00)
        self.assertEqual(sk["transaction_count"], 3)
        self.assertEqual(sk["unique_sales_customers"], 2)
        self.assertAlmostEqual(sk["average_order_value"], 116.67, places=2)
        self.assertEqual(len(sk["daily_sales"]), 2)
        self.assertEqual(sk["category_breakdown"][0]["category"], "Tech")
        self.assertEqual(ck["customer_record_count"], 2)
        self.assertEqual(ck["unique_cities"], 2)


class EndToEndLocalPipelineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = {
            k: os.environ.get(k)
            for k in ("STORAGE_MODE", "LOCAL_DATALAKE_ROOT", "LOCAL_BUCKET_NAME")
        }
        os.environ["STORAGE_MODE"] = "local"
        os.environ["LOCAL_DATALAKE_ROOT"] = self._tmp.name
        os.environ["LOCAL_BUCKET_NAME"] = "test-medallion-bucket"

    def tearDown(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_full_sample_datasets_end_to_end(self):
        cust_bytes = (ROOT / "sample_data" / "customers.json").read_bytes()
        sales_bytes = (ROOT / "sample_data" / "sales.csv").read_bytes()

        # Run customers JSON
        up_c = upload_bytes_to_incoming("customers.json", cust_bytes)
        res_c = run_pipeline_for_key(up_c["key"], bucket=up_c["bucket"])
        self.assertEqual(res_c["status"], "SUCCESS", msg=res_c.get("error"))
        self.assertEqual(res_c["silver"]["input_record_count"], 221)
        self.assertEqual(res_c["silver"]["valid_record_count"], 210)
        self.assertEqual(res_c["silver"]["rejected_record_count"], 6)
        self.assertEqual(res_c["silver"]["duplicate_record_count"], 5)

        # Run sales CSV
        up_s = upload_bytes_to_incoming("sales.csv", sales_bytes)
        res_s = run_pipeline_for_key(up_s["key"], bucket=up_s["bucket"])
        self.assertEqual(res_s["status"], "SUCCESS", msg=res_s.get("error"))
        self.assertEqual(res_s["silver"]["input_record_count"], 550)
        self.assertEqual(res_s["silver"]["valid_record_count"], 520)
        self.assertEqual(res_s["silver"]["rejected_record_count"], 18)
        self.assertEqual(res_s["silver"]["duplicate_record_count"], 12)
        self.assertGreaterEqual(res_s["silver"]["date_partition_count"], 25)

        # Verify snapshot reconciliation and Gold revenue == exact Silver CSV sum
        snap = get_dashboard_snapshot()
        self.assertEqual(snap["summary"]["latest_input_records"], 771)
        self.assertEqual(snap["summary"]["latest_valid_records"], 730)
        self.assertEqual(snap["summary"]["latest_rejected_records"], 24)
        self.assertEqual(snap["summary"]["latest_duplicate_records"], 17)

        expected_revenue = sum(Decimal(r["amount"]) for r in snap["silver"]["sales_records"])
        self.assertAlmostEqual(snap["gold"]["kpis"]["total_revenue"], float(expected_revenue), places=2)

        # Verify lineage links Source -> Bronze -> Silver -> Gold
        for lin in snap["lineage"]["records"]:
            self.assertEqual(lin["status"], "SUCCESS")
            self.assertTrue(lin["source_key"].startswith("incoming/"))
            self.assertTrue(lin["bronze_key"].startswith("bronze/"))
            self.assertTrue(lin["silver_key"].startswith("silver/"))
            self.assertTrue(lin["kpi_summary_key"].startswith("gold/"))
            self.assertTrue(lin["dashboard_key"].startswith("gold/"))

    def test_missing_schema_columns_reports_accurately(self):
        bad_csv = b"wrong_col,customer,amount\n1,Ravi,100\n"
        up = upload_bytes_to_incoming("bad_sales.csv", bad_csv)
        res = run_pipeline_for_key(up["key"], bucket=up["bucket"])
        self.assertEqual(res["status"], "FAILED")
        self.assertIn("missing required columns", res["error"].lower())
        self.assertIsNotNone(res["lineage"])
        self.assertEqual(res["lineage"]["status"], "FAILED")

    def test_json_sales_ingestion_supported(self):
        payload = json.dumps([
            {"transaction_id": "J1", "customer": "Ravi", "amount": 250.5, "date": "2026-12-20", "category": "Tech"},
            {"transaction_id": "J1", "customer": "Ravi", "amount": 250.5, "date": "2026-12-20", "category": "Tech"},
        ]).encode("utf-8")
        up = upload_bytes_to_incoming("sales_batch.json", payload)
        res = run_pipeline_for_key(up["key"], bucket=up["bucket"])
        self.assertEqual(res["status"], "SUCCESS", msg=res.get("error"))
        self.assertEqual(res["silver"]["dataset"], "sales")
        self.assertEqual(res["silver"]["valid_record_count"], 1)
        self.assertEqual(res["silver"]["duplicate_record_count"], 1)

    def test_flask_endpoints_and_dashboard_html(self):
        import app as web_app

        # Seed small valid data
        up = upload_bytes_to_incoming(
            "mini_sales.csv",
            b"transaction_id,customer,amount,date,category\nM1,Ravi,500,2026-12-20,Electronics\n",
        )
        run_pipeline_for_key(up["key"], bucket=up["bucket"])

        client = web_app.app.test_client()
        home = client.get("/")
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        for tab_label in (
            "Overview Dashboard",
            "Bronze Layer",
            "Silver Layer",
            "Gold Layer",
            "Data Lineage",
            "Rejected Records",
        ):
            self.assertIn(tab_label, html)

        health = client.get("/api/health").get_json()
        self.assertTrue(health["ok"])
        self.assertEqual(health["storage_mode"], "local")

        dash = client.get("/api/dashboard").get_json()
        self.assertEqual(dash["gold"]["kpis"]["total_revenue"], 500.0)

        # Test upload endpoint
        resp = client.post(
            "/api/upload",
            data={"file": (io.BytesIO(b"customer_id,customer,city\nC1,Ravi,Hyderabad\n"), "up_customers.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["pipeline"]["status"], "SUCCESS")

    def test_aws_mode_separation_metadata(self):
        self.assertEqual(get_storage_mode(), "local")
        aws_info = check_aws_connectivity()
        self.assertIn("boto3_installed", aws_info)
        self.assertIn("aws_ready", aws_info)

    def test_local_s3_client_path_safety(self):
        local = LocalS3Client(root=Path(self._tmp.name))
        with self.assertRaises(ValueError):
            local.put_object(Bucket="test-bucket", Key="../escape.txt", Body=b"x")


if __name__ == "__main__":
    unittest.main()

"""Gold layer: calculate business KPIs, executive reports, and standalone HTML dashboard.

All KPIs and metrics are strictly calculated from validated, deduplicated Silver records.
"""
import csv
import html
import io
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from common import date_partition, put_json, put_text, safe_filename, utc_now
from storage import get_s3_client

# Lazily populated; kept for test mocking compatibility.
s3 = None


def _get_client():
    return s3 if s3 is not None else get_s3_client()


def _q2(value):
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _read_csv(client, bucket, key):
    body = client.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(body)))


def _money(value):
    return f"{float(value):,.2f}"


def _safe(value):
    return html.escape(str(value if value is not None else ""))


def _bar_chart(items, value_label="$", color_class=""):
    if not items:
        return '<p class="empty">No chart data available for this dataset.</p>'
    max_value = max(float(v) for _, v in items) or 1.0
    chunks = []
    for label, value in items:
        width = max(2.0, (float(value) / max_value) * 100.0)
        formatted = f"{value_label}{_money(value)}" if value_label == "$" else f"{int(value):,} {value_label}"
        chunks.append(
            f'<div class="bar-row"><div class="bar-label" title="{_safe(label)}">{_safe(label)}</div>'
            f'<div class="bar-track"><div class="bar-fill {color_class}" style="width:{width:.1f}%"></div></div>'
            f'<div class="bar-value">{_safe(formatted)}</div></div>'
        )
    return "".join(chunks)


def _table(headers, rows, empty_message="No records available"):
    if not rows:
        return f'<div class="empty">{_safe(empty_message)}</div>'
    th = "".join(f"<th>{_safe(h)}</th>" for h in headers)
    body = []
    for row in rows:
        body.append("<tr>" + "".join(f"<td>{_safe(row.get(h, ''))}</td>" for h in headers) + "</tr>")
    return f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def compute_sales_kpis(sales_rows, customer_rows=None):
    """Compute Gold KPIs strictly from Silver sales (and optional Silver customer master)."""
    customer_lookup = {}
    for crow in customer_rows or []:
        name_key = (crow.get("customer") or "").strip().lower()
        if name_key:
            customer_lookup[name_key] = crow

    total_revenue = Decimal("0")
    daily = defaultdict(lambda: {"revenue": Decimal("0"), "count": 0, "customers": set()})
    category_map = defaultdict(lambda: {"revenue": Decimal("0"), "count": 0})
    customer_map = defaultdict(lambda: {"revenue": Decimal("0"), "count": 0, "city": "Unknown", "segment": "Standard"})
    city_rev_map = defaultdict(lambda: {"revenue": Decimal("0"), "count": 0})

    for row in sales_rows:
        amount = Decimal(str(row["amount"]))
        biz_date = row["date"]
        cust = row["customer"].strip()
        category = (row.get("category") or "General").strip() or "General"
        lookup = customer_lookup.get(cust.lower(), {})
        city = (row.get("city") or lookup.get("city") or "Unknown").strip() or "Unknown"
        segment = (lookup.get("segment") or "Standard").strip() or "Standard"

        total_revenue += amount
        daily[biz_date]["revenue"] += amount
        daily[biz_date]["count"] += 1
        daily[biz_date]["customers"].add(cust)

        category_map[category]["revenue"] += amount
        category_map[category]["count"] += 1

        customer_map[cust]["revenue"] += amount
        customer_map[cust]["count"] += 1
        customer_map[cust]["city"] = city
        customer_map[cust]["segment"] = segment

        city_rev_map[city]["revenue"] += amount
        city_rev_map[city]["count"] += 1

    tx_count = len(sales_rows)
    avg_order = _q2(total_revenue / tx_count) if tx_count else Decimal("0.00")

    daily_sales = [
        [day, float(_q2(vals["revenue"])), vals["count"]]
        for day, vals in sorted(daily.items())
    ]

    category_breakdown = [
        {
            "category": cat,
            "revenue": float(_q2(vals["revenue"])),
            "transactions": vals["count"],
            "share_pct": round((float(vals["revenue"]) / float(total_revenue) * 100.0) if total_revenue > 0 else 0.0, 2),
        }
        for cat, vals in sorted(category_map.items(), key=lambda x: x[1]["revenue"], reverse=True)
    ]

    customer_stats = [
        {
            "customer": name,
            "city": vals["city"],
            "segment": vals["segment"],
            "total_spent": float(_q2(vals["revenue"])),
            "transactions": vals["count"],
            "avg_order_value": float(_q2(vals["revenue"] / vals["count"])) if vals["count"] else 0.0,
        }
        for name, vals in sorted(customer_map.items(), key=lambda x: x[1]["revenue"], reverse=True)
    ]

    city_revenue = [
        {
            "city": city,
            "revenue": float(_q2(vals["revenue"])),
            "transactions": vals["count"],
        }
        for city, vals in sorted(city_rev_map.items(), key=lambda x: x[1]["revenue"], reverse=True)
    ]

    return {
        "total_revenue": float(_q2(total_revenue)),
        "transaction_count": tx_count,
        "average_order_value": float(avg_order),
        "unique_sales_customers": len(customer_map),
        "daily_sales": daily_sales,
        "category_breakdown": category_breakdown,
        "customer_stats": customer_stats,
        "city_revenue": city_revenue,
    }


def compute_customer_kpis(customer_rows):
    """Compute customer master statistics strictly from Silver customer records."""
    city_counts = Counter((r.get("city") or "Unknown").strip() or "Unknown" for r in customer_rows)
    segment_counts = Counter((r.get("segment") or "Standard").strip() or "Standard" for r in customer_rows)
    return {
        "customer_record_count": len(customer_rows),
        "unique_cities": len(city_counts),
        "city_distribution": [
            {"city": city, "count": count}
            for city, count in city_counts.most_common()
        ],
        "segment_distribution": [
            {"segment": seg, "count": count}
            for seg, count in segment_counts.most_common()
        ],
    }


def _build_executive_report(kpis, event):
    top_customers = kpis.get("customer_stats", [])[:5]
    top_categories = kpis.get("category_breakdown", [])[:5]
    daily = kpis.get("daily_sales", [])
    peak_day = max(daily, key=lambda x: x[1]) if daily else None

    highlights = []
    if kpis.get("transaction_count", 0) > 0:
        highlights.append(
            f"Processed {kpis['transaction_count']:,} validated Silver sales transactions totaling ${kpis['total_revenue']:,.2f} "
            f"(average order value ${kpis.get('average_order_value', 0):,.2f})."
        )
    if peak_day:
        highlights.append(f"Peak revenue day was {peak_day[0]} with ${peak_day[1]:,.2f} across {peak_day[2]:,} transactions.")
    if top_customers:
        highlights.append(f"Top customer was {top_customers[0]['customer']} with ${top_customers[0]['total_spent']:,.2f} spent.")
    if top_categories:
        highlights.append(f"Leading category was {top_categories[0]['category']} ({top_categories[0]['share_pct']:.1f}% of revenue).")
    if kpis.get("customer_record_count", 0) > 0:
        highlights.append(
            f"Customer master holds {kpis['customer_record_count']:,} deduplicated Silver profiles across {kpis.get('unique_cities', 0)} cities."
        )

    return {
        "report_title": "Medallion Pipeline Executive Report",
        "generated_at": kpis["generated_at"],
        "execution_id": event.get("execution_id"),
        "dataset": kpis["dataset_processed"],
        "source_key": event.get("source_key"),
        "bronze_key": event.get("bronze_key"),
        "silver_key": event.get("silver_key"),
        "kpi_summary_key": event.get("kpi_summary_key"),
        "quality_summary": {
            "input_records": event.get("input_record_count", 0),
            "valid_records": event.get("valid_record_count", 0),
            "rejected_records": event.get("rejected_record_count", 0),
            "duplicate_records": event.get("duplicate_record_count", 0),
            "missing_value_ratio": event.get("missing_value_ratio", 0.0),
        },
        "highlights": highlights,
        "top_customers": top_customers,
        "top_categories": top_categories,
        "peak_day": {"date": peak_day[0], "revenue": peak_day[1], "transactions": peak_day[2]} if peak_day else None,
    }


def _dashboard_html(kpis, event, sales_rows, customer_rows):
    generated = _safe(kpis["generated_at"])
    dataset = _safe(kpis["dataset_processed"])
    revenue = _money(kpis["total_revenue"])
    tx_count = kpis["transaction_count"]
    aov = _money(kpis.get("average_order_value", 0))
    customer_count = kpis["customer_record_count"]
    valid_count = event.get("valid_record_count", 0)
    input_count = event.get("input_record_count", 0)
    rejected_count = event.get("rejected_record_count", 0)
    duplicate_count = event.get("duplicate_record_count", 0)
    bronze_key = _safe(event.get("bronze_key", "Not recorded"))
    silver_key = _safe(event.get("silver_key", "Not recorded"))
    gold_key = _safe(event.get("kpi_summary_key", "Created in this report"))

    daily_chart = _bar_chart([(d, a) for d, a, _ in kpis["daily_sales"][-15:]], "$", "teal")
    customer_chart = _bar_chart(
        [(c["customer"], c["total_spent"]) for c in kpis.get("customer_stats", [])[:10]],
        "$",
        "purple",
    )
    category_chart = _bar_chart(
        [(c["category"], c["revenue"]) for c in kpis.get("category_breakdown", [])[:10]],
        "$",
        "",
    )
    city_chart = _bar_chart(
        [(c["city"], c["count"]) for c in kpis.get("city_distribution", [])[:10]],
        "customers",
        "teal",
    )
    sales_headers = list(sales_rows[0].keys()) if sales_rows else ["transaction_id", "customer", "amount", "date"]
    customer_headers = list(customer_rows[0].keys()) if customer_rows else ["customer_id", "customer", "city"]

    sales_table = _table(sales_headers, sales_rows[:100], "No sales records in this run")
    customer_table = _table(customer_headers, customer_rows[:100], "No customer records in this run")
    daily_table = _table(
        ["Business date", "Revenue", "Transactions"],
        [
            {"Business date": d, "Revenue": f"${_money(a)}", "Transactions": n}
            for d, a, n in kpis["daily_sales"]
        ],
        "No daily sales data",
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Medallion Data Platform | Executive Report</title>
<style>
:root{{--bg:#f4f7fb;--ink:#14213d;--muted:#5e6e87;--line:#e2e8f2;--blue:#2563eb;--teal:#0d9488;--purple:#7c3aed;--gold:#d97706;}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif;color:var(--ink)}}
.wrap{{max-width:1280px;margin:28px auto;padding:0 22px}}.hero{{padding:30px;border-radius:20px;color:#fff;background:linear-gradient(120deg,#1e3a8a,#4f46e5 52%,#0d9488);box-shadow:0 18px 40px #1e3a8a2b}}
.eyebrow{{font-size:11px;letter-spacing:2px;text-transform:uppercase;opacity:.85;font-weight:700}}h1{{font-size:clamp(26px,3.6vw,38px);margin:8px 0}}.sub{{font-size:13px;opacity:.9;overflow-wrap:anywhere}}
.section-title{{font-size:19px;margin:28px 0 12px;font-weight:700}}.layers,.metrics,.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:16px;margin-top:14px}}
.layer,.metric,.panel{{background:#fff;border:1px solid var(--line);border-radius:16px;padding:18px;box-shadow:0 6px 20px #0f172a08;min-width:0}}
.layer-top{{display:flex;justify-content:space-between;align-items:center;gap:8px}}.layer h3{{margin:0;font-size:16px}}.status{{background:#ccfbf1;color:#0f766e;border-radius:99px;padding:5px 10px;font-size:11px;font-weight:700}}
.layer p,.muted{{color:var(--muted);font-size:13px;line-height:1.5}}.path{{font:11px Consolas,monospace;background:#f1f5f9;padding:8px 10px;border-radius:8px;overflow-wrap:anywhere;color:#334155}}
.metric .label{{color:var(--muted);font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.4px}}.metric .value{{font-size:27px;font-weight:800;margin-top:8px}}.metric.blue{{border-top:4px solid var(--blue)}}.metric.teal{{border-top:4px solid var(--teal)}}.metric.purple{{border-top:4px solid var(--purple)}}.metric.gold{{border-top:4px solid var(--gold)}}
.panel h3{{margin:0 0 14px;font-size:16px}}.bar-row{{display:grid;grid-template-columns:120px 1fr 120px;gap:10px;align-items:center;margin:11px 0;font-size:12px}}.bar-label{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#475569;font-weight:500}}.bar-track{{height:12px;background:#e8eef7;border-radius:99px;overflow:hidden}}.bar-fill{{height:100%;border-radius:99px;background:linear-gradient(90deg,#2563eb,#4f46e5)}}.bar-fill.teal{{background:linear-gradient(90deg,#0d9488,#14b8a6)}}.bar-fill.purple{{background:linear-gradient(90deg,#7c3aed,#2563eb)}}.bar-value{{text-align:right;color:#334155;font-variant-numeric:tabular-nums;font-weight:600}}
.table-wrap{{overflow-x:auto;border:1px solid var(--line);border-radius:12px}}table{{border-collapse:collapse;width:100%;font-size:13px;min-width:520px}}th,td{{padding:10px 14px;text-align:left;border-bottom:1px solid #edf1f6;white-space:nowrap}}th{{background:#f1f5fb;color:#475569;font-size:11px;text-transform:uppercase;letter-spacing:.5px}}tbody tr:nth-child(even){{background:#f9fbff}}tbody tr:hover{{background:#eff6ff}}
.empty{{color:var(--muted);padding:16px;background:#f8fafc;border-radius:10px;font-size:13px}}.footer{{text-align:center;color:var(--muted);font-size:12px;padding:28px}}
</style></head><body><main class="wrap">
<header class="hero"><div class="eyebrow">Data Platform · Medallion Architecture · Gold Executive Report</div>
<h1>Executive Data &amp; KPI Dashboard</h1><div class="sub">Dataset: {dataset} · Execution: {_safe(event.get("execution_id", "N/A"))} · Generated: {generated}</div></header>
<h2 class="section-title">Pipeline layers</h2>
<section class="layers">
<div class="layer"><div class="layer-top"><h3>Bronze Layer</h3><span class="status">STORED</span></div><p>Raw immutable copy with ingestion timestamp &amp; checksum.</p><div class="path">{bronze_key}</div></div>
<div class="layer"><div class="layer-top"><h3>Silver Layer</h3><span class="status">VALIDATED</span></div><p>Schema checked, normalized, deduplicated &amp; partitioned.</p><div class="path">{silver_key}</div></div>
<div class="layer"><div class="layer-top"><h3>Gold Layer</h3><span class="status">PUBLISHED</span></div><p>Business KPIs calculated exclusively from Silver records.</p><div class="path">{gold_key}</div></div>
</section>
<h2 class="section-title">Data quality &amp; processing summary</h2>
<section class="metrics">
<div class="metric blue"><div class="label">Input records</div><div class="value">{input_count:,}</div></div>
<div class="metric teal"><div class="label">Valid / Silver records</div><div class="value">{valid_count:,}</div></div>
<div class="metric gold"><div class="label">Rejected records</div><div class="value">{rejected_count:,}</div></div>
<div class="metric purple"><div class="label">Duplicates removed</div><div class="value">{duplicate_count:,}</div></div>
</section>
<h2 class="section-title">Executive KPIs</h2>
<section class="metrics">
<div class="metric blue"><div class="label">Total revenue</div><div class="value">${revenue}</div></div>
<div class="metric teal"><div class="label">Transactions</div><div class="value">{tx_count:,}</div></div>
<div class="metric purple"><div class="label">Average order value</div><div class="value">${aov}</div></div>
<div class="metric gold"><div class="label">Customer profiles</div><div class="value">{customer_count:,}</div></div>
</section>
<h2 class="section-title">Visual analytics</h2>
<section class="charts">
<div class="panel"><h3>Daily revenue (recent days)</h3>{daily_chart}</div>
<div class="panel"><h3>Top customers by revenue</h3>{customer_chart}</div>
<div class="panel"><h3>Category revenue distribution</h3>{category_chart}</div>
<div class="panel"><h3>Customer distribution by city</h3>{city_chart}</div>
</section>
<h2 class="section-title">Daily KPI summary · Gold</h2>
<section class="panel">{daily_table}</section>
<h2 class="section-title">Curated sales sample · Silver</h2>
<section class="panel">{sales_table}</section>
<h2 class="section-title">Curated customer sample · Silver</h2>
<section class="panel">{customer_table}</section>
<footer class="footer">Automated Medallion Pipeline · Bronze → Silver → Gold · Curated Silver Data Only</footer>
</main></body></html>"""


def lambda_handler(event, context):
    client = _get_client()
    bucket = event["bucket"]
    dataset = event["dataset"]
    silver_key = event["silver_key"]
    now = utc_now()
    partition = date_partition(now)

    sales_rows, customer_rows = [], []
    if dataset == "sales":
        sales_rows = _read_csv(client, bucket, silver_key)
    elif dataset == "customers":
        customer_rows = _read_csv(client, bucket, silver_key)
    else:
        raise ValueError(f"Unsupported dataset for KPI generation: {dataset}")

    sales_kpis = compute_sales_kpis(sales_rows, customer_rows)
    customer_kpis = compute_customer_kpis(customer_rows)

    kpis = {
        "generated_at": now.isoformat(),
        "dataset_processed": dataset,
        "execution_id": event.get("execution_id"),
        "silver_source_key": silver_key,
        **sales_kpis,
        **customer_kpis,
    }

    source_stem = safe_filename(event.get("filename", dataset).rsplit(".", 1)[0])
    summary_key = f"gold/{partition}/kpi_summary_{source_stem}.json"
    dashboard_key = f"gold/{partition}/dashboard_{source_stem}.html"
    exec_report_key = f"gold/{partition}/executive_report_{source_stem}.json"

    put_json(client, bucket, summary_key, kpis)

    report_event = {**event, "kpi_summary_key": summary_key}
    executive_report = _build_executive_report(kpis, report_event)
    put_json(client, bucket, exec_report_key, executive_report)

    dashboard = _dashboard_html(kpis, report_event, sales_rows, customer_rows)
    put_text(client, bucket, dashboard_key, dashboard, "text/html; charset=utf-8")

    return {
        **event,
        "kpi_summary_key": summary_key,
        "dashboard_key": dashboard_key,
        "executive_report_key": exec_report_key,
        "gold_processed_at": now.isoformat(),
        "kpi_metrics": {
            "total_revenue": kpis["total_revenue"],
            "transaction_count": kpis["transaction_count"],
            "average_order_value": kpis["average_order_value"],
            "customer_record_count": kpis["customer_record_count"],
        },
    }

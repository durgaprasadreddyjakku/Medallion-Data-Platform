"""One-time deterministic generator for expanded sample datasets.

Preserves the original 30 customers (from sample_data/backups/customers.json.orig)
and generates:
  - sample_data/customers.json: 210 valid + 6 invalid + 5 duplicates = 221 records
  - sample_data/sales.csv:      520 valid + 18 invalid + 12 duplicates = 550 records

Do NOT run this automatically on every pipeline execution.
"""
import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "sample_data"
BACKUP_DIR = SAMPLE_DIR / "backups"

SEED = 20261222

CITIES = [
    "Hyderabad",
    "Chennai",
    "Bengaluru",
    "Warangal",
    "Vijayawada",
    "Pune",
    "Mumbai",
    "Kochi",
    "Visakhapatnam",
    "Coimbatore",
    "Delhi",
    "Ahmedabad",
]

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan", "Krishna", "Ishaan",
    "Shaurya", "Atharv", "Rohan", "Karthik", "Pranav", "Nikhil", "Siddharth", "Gautam", "Tarun", "Yash",
    "Ananya", "Diya", "Aadhya", "Saanvi", "Pari", "Myra", "Aarohi", "Ira", "Navya", "Meera",
    "Kavya", "Shreya", "Neha", "Anjali", "Riya", "Sindhu", "Harini", "Deepika", "Sravani", "Pallavi",
    "Suresh", "Ramesh", "Mahesh", "Ganesh", "Rajesh", "Naresh", "Dinesh", "Venkat", "Prakash", "Srinivas",
    "Padma", "Revathi", "Sowmya", "Shilpa", "Gayathri", "Vasudha", "Lavanya", "Aparna", "Radha", "Chitra",
]

LAST_NAMES = [
    "Reddy", "Rao", "Nair", "Iyer", "Sharma", "Verma", "Patel", "Gupta", "Mehta", "Joshi",
    "Kulkarni", "Desai", "Menon", "Pillai", "Choudhary", "Agarwal", "Banerjee", "Das", "Bose", "Naidu",
    "Varma", "Raju", "Murthy", "Sastry", "Prasad", "Krishnan", "Subramanian", "Natarajan", "Kaur", "Malhotra",
]

SEGMENTS = ["Enterprise", "Premium", "Regular", "New"]
SEGMENT_WEIGHTS = [12, 28, 42, 18]

CATEGORIES = [
    ("Electronics", 1800, 12500),
    ("Fashion", 650, 4800),
    ("Home & Living", 900, 7400),
    ("Groceries", 280, 2200),
    ("Health & Beauty", 420, 3100),
    ("Sports & Outdoors", 750, 6200),
    ("Books & Stationery", 220, 1650),
]

PAYMENT_METHODS = ["UPI", "Credit Card", "Debit Card", "Net Banking", "Wallet"]
PAYMENT_WEIGHTS = [38, 28, 16, 12, 6]


def generate_customers(rng: random.Random):
    orig_path = BACKUP_DIR / "customers.json.orig"
    orig_customers = json.loads(orig_path.read_text(encoding="utf-8")) if orig_path.is_file() else []

    valid = []
    used_names = set()
    start_date = date(2024, 1, 10)

    # Preserve all original 30 customers with enriched metadata
    for idx, c in enumerate(orig_customers, start=1):
        name = c["customer"].strip()
        used_names.add(name.lower())
        city = c.get("city", "Hyderabad")
        signup = (start_date + timedelta(days=idx * 9)).isoformat()
        slug = name.lower().replace(" ", ".")
        valid.append({
            "customer_id": c["customer_id"],
            "customer": name,
            "city": city,
            "email": f"{slug}@example.com",
            "segment": rng.choices(SEGMENTS, weights=SEGMENT_WEIGHTS, k=1)[0],
            "signup_date": signup,
        })

    # Expand to 210 valid unique customers (include 6 valid rows with blank city -> normalized to Unknown)
    idx = len(valid) + 1
    while len(valid) < 210:
        first = rng.choice(FIRST_NAMES)
        last = rng.choice(LAST_NAMES)
        name = f"{first} {last}"
        if name.lower() in used_names:
            continue
        used_names.add(name.lower())
        city = "" if len(valid) in {45, 78, 112, 149, 173, 198} else rng.choice(CITIES)
        signup = (start_date + timedelta(days=rng.randint(15, 980))).isoformat()
        slug = f"{first.lower()}.{last.lower()}{idx}"
        valid.append({
            "customer_id": f"C{idx:03d}",
            "customer": name,
            "city": city,
            "email": f"{slug}@example.com",
            "segment": rng.choices(SEGMENTS, weights=SEGMENT_WEIGHTS, k=1)[0],
            "signup_date": signup,
        })
        idx += 1

    # Controlled 6 invalid customer records
    invalid = [
        {"customer_id": "", "customer": "Missing ID User", "city": "Hyderabad", "email": "missingid@example.com", "segment": "Regular", "signup_date": "2026-03-15"},
        {"customer_id": "C901", "customer": "", "city": "Chennai", "email": "noname@example.com", "segment": "Regular", "signup_date": "2026-04-12"},
        {"customer_id": "C902", "customer": "Bad Email Customer", "city": "Pune", "email": "not-an-email", "segment": "New", "signup_date": "2026-05-01"},
        {"customer_id": "C903", "customer": "Bad Date Customer", "city": "Bengaluru", "email": "baddate@example.com", "segment": "Premium", "signup_date": "2026-02-30"},
        {"customer_id": None, "customer": "Null ID Customer", "city": "Delhi", "email": "nullid@example.com", "segment": "Regular", "signup_date": "2026-06-20"},
        {"customer_id": "C904", "customer": "   ", "city": "Kochi", "email": "blankname@example.com", "segment": "New", "signup_date": "2026-07-08"},
    ]

    # Controlled 5 duplicate customer records
    duplicates = [
        dict(valid[0]),
        dict(valid[4]),
        dict(valid[19]),
        dict(valid[55]),
        dict(valid[120]),
    ]

    # Insert invalid & duplicates at fixed deterministic positions
    combined = list(valid)
    insert_positions = [35, 70, 105, 140, 175, 200, 48, 92, 130, 162, 188]
    extras = invalid + duplicates
    for pos, rec in sorted(zip(insert_positions, extras), reverse=True):
        combined.insert(pos, rec)

    return combined, valid, invalid, duplicates


def generate_sales(rng: random.Random, valid_customers):
    end_day = date(2026, 12, 22)
    start_day = end_day - timedelta(days=29)  # 30 business days

    # Favor top/repeat customers realistically using Zipf-like weights
    cust_weights = [max(1.0, 20.0 / ((i + 2) ** 0.55)) for i in range(len(valid_customers))]

    valid = []
    for i in range(1, 521):
        cust = rng.choices(valid_customers, weights=cust_weights, k=1)[0]
        cat_name, low, high = rng.choices(CATEGORIES, weights=[24, 18, 15, 16, 10, 9, 8], k=1)[0]
        amount = round(rng.uniform(low, high), 2)
        day_offset = rng.randint(0, 29)
        tx_date = (start_day + timedelta(days=day_offset))
        # Slight weekend sales bump
        if tx_date.weekday() >= 5:
            amount = round(amount * rng.uniform(1.05, 1.25), 2)
        city = cust["city"] if cust["city"] else "Unknown"
        valid.append({
            "transaction_id": f"TX{1000 + i}",
            "customer": cust["customer"],
            "amount": f"{amount:.2f}",
            "date": tx_date.isoformat(),
            "category": cat_name,
            "city": city,
            "payment_method": rng.choices(PAYMENT_METHODS, weights=PAYMENT_WEIGHTS, k=1)[0],
        })

    # Controlled 18 invalid sales records exercising every validation rule
    invalid = [
        {"transaction_id": "TX9001", "customer": "Ravi", "amount": "not_a_number", "date": "2026-12-16", "category": "Electronics", "city": "Hyderabad", "payment_method": "UPI"},
        {"transaction_id": "TX9002", "customer": "", "amount": "1500.00", "date": "2026-12-16", "category": "Fashion", "city": "Chennai", "payment_method": "Credit Card"},
        {"transaction_id": "", "customer": "Kumar", "amount": "2450.00", "date": "2026-12-15", "category": "Groceries", "city": "Chennai", "payment_method": "UPI"},
        {"transaction_id": "TX9004", "customer": "Priya", "amount": "-450.00", "date": "2026-12-14", "category": "Fashion", "city": "Hyderabad", "payment_method": "Debit Card"},
        {"transaction_id": "TX9005", "customer": "Anil", "amount": "3200.00", "date": "2026-13-45", "category": "Home & Living", "city": "Warangal", "payment_method": "Net Banking"},
        {"transaction_id": "TX9006", "customer": "Sandeep", "amount": "", "date": "2026-12-10", "category": "Electronics", "city": "Vijayawada", "payment_method": "UPI"},
        {"transaction_id": "TX9007", "customer": "Meena", "amount": "1890.00", "date": "12/08/2026", "category": "Health & Beauty", "city": "Hyderabad", "payment_method": "Wallet"},
        {"transaction_id": "TX9008", "customer": "Arjun", "amount": "N/A", "date": "2026-12-09", "category": "Sports & Outdoors", "city": "Bengaluru", "payment_method": "Credit Card"},
        {"transaction_id": "TX9009", "customer": "Divya", "amount": "-99.95", "date": "2026-12-05", "category": "Books & Stationery", "city": "Chennai", "payment_method": "UPI"},
        {"transaction_id": "TX9010", "customer": "Rahul", "amount": "2100.00", "date": "", "category": "Groceries", "city": "Warangal", "payment_method": "Debit Card"},
        {"transaction_id": "", "customer": "", "amount": "bad_val", "date": "2026-12-02", "category": "Electronics", "city": "Pune", "payment_method": "UPI"},
        {"transaction_id": "TX9012", "customer": "Sneha", "amount": "4120.50", "date": "2026-02-29", "category": "Fashion", "city": "Hyderabad", "payment_method": "Credit Card"},
        {"transaction_id": "TX9013", "customer": "Vikram", "amount": "abc", "date": "2026-11-30", "category": "Home & Living", "city": "Pune", "payment_method": "Net Banking"},
        {"transaction_id": "TX9014", "customer": "Kavya", "amount": "-1250.00", "date": "2026-11-28", "category": "Electronics", "city": "Vijayawada", "payment_method": "UPI"},
        {"transaction_id": "TX9015", "customer": "   ", "amount": "860.00", "date": "2026-11-27", "category": "Groceries", "city": "Bengaluru", "payment_method": "Wallet"},
        {"transaction_id": "TX9016", "customer": "Manoj", "amount": "1750.00", "date": "not-a-date", "category": "Sports & Outdoors", "city": "Bengaluru", "payment_method": "Debit Card"},
        {"transaction_id": "TX9017", "customer": "Pooja", "amount": "null", "date": "2026-11-25", "category": "Health & Beauty", "city": "Chennai", "payment_method": "UPI"},
        {"transaction_id": "", "customer": "Sai", "amount": "5300.00", "date": "2026-11-24", "category": "Electronics", "city": "Hyderabad", "payment_method": "Credit Card"},
    ]

    # Controlled 12 exact duplicate sales records
    dup_indices = [0, 15, 42, 88, 125, 173, 219, 267, 311, 364, 418, 489]
    duplicates = [dict(valid[idx]) for idx in dup_indices]

    combined = list(valid)
    extras = invalid + duplicates
    step = len(combined) // len(extras)
    positions = [min(len(combined), (i + 1) * step) for i in range(len(extras))]
    for pos, rec in sorted(zip(positions, extras), reverse=True):
        combined.insert(pos, rec)

    return combined, valid, invalid, duplicates


def main():
    rng = random.Random(SEED)
    customers, valid_cust, invalid_cust, dup_cust = generate_customers(rng)
    sales, valid_sales, invalid_sales, dup_sales = generate_sales(rng, valid_cust)

    cust_out = SAMPLE_DIR / "customers.json"
    cust_out.write_text(json.dumps(customers, indent=2), encoding="utf-8")

    sales_out = SAMPLE_DIR / "sales.csv"
    fieldnames = ["transaction_id", "customer", "amount", "date", "category", "city", "payment_method"]
    with sales_out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(sales)

    print(f"Customers written to {cust_out}: total={len(customers)} (valid={len(valid_cust)}, invalid={len(invalid_cust)}, duplicates={len(dup_cust)})")
    print(f"Sales written to {sales_out}: total={len(sales)} (valid={len(valid_sales)}, invalid={len(invalid_sales)}, duplicates={len(dup_sales)})")


if __name__ == "__main__":
    main()

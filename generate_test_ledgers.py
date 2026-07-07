"""
Generate matching ledger files for TestCSV/FILE_01..FILE_56 bank statements.

Each category gets different error profiles:
  01-10  Clean Data          — perfect match ledgers, zero errors
  11-20  Deliberate Errors   — unmatched, rounding, duplicates, wrong dates
  21-30  Stress & Edge Cases — missing fields, mangled descriptions, format oddities
  31-40  Anomaly & Fraud     — suspicious large round amounts, same-day duplicates
  41-56  Mixed Everything    — random combination of all error types
"""

import csv
import os
import random
import copy
from datetime import datetime, timedelta

random.seed(42)  # reproducible

SRC_DIR = os.path.join(os.path.dirname(__file__), "TestCSV")
OUT_DIR = SRC_DIR  # ledgers sit alongside bank files

SUPPLIERS = [
    "Chadwicks Group", "Dulux Paints Ireland", "McMahons Builders Providers",
    "Celtic Paints Ireland", "Heiton Steel", "Grant Engineering Ireland",
    "Panda Recycling", "Calor Ireland", "Flogas Ireland", "Electric Ireland",
    "Irish Water", "Bord Gais Energy", "Kilsaran Concrete", "CRH Plc",
]

CATEGORIES = [
    "Cost of Goods Sold", "Utilities", "Wages", "Sales Revenue",
    "Office Supplies", "Insurance", "Professional Fees", "Marketing",
    "Rent", "Equipment", "Transport", "Maintenance",
]


def read_bank_csv(path: str) -> list[dict]:
    """Read a bank CSV and return normalised rows."""
    with open(path, "r", encoding="utf-8") as f:
        raw = f.readlines()

    # Find header
    header_idx = 0
    for i, line in enumerate(raw):
        s = line.strip().lower()
        if "date" in s and "description" in s:
            header_idx = i
            break

    reader = csv.DictReader(raw[header_idx:])
    rows = []
    for raw_row in reader:
        row = {k.strip().lower(): (v.strip() if v else "") for k, v in raw_row.items()}
        date_val = row.get("transaction_date") or row.get("date") or ""
        desc = row.get("description") or ""
        debit = row.get("debit", "").replace(",", "").replace("€", "").replace("£", "").replace("$", "")
        credit = row.get("credit", "").replace(",", "").replace("€", "").replace("£", "").replace("$", "")
        # Strip currency codes
        for code in ["EUR", "GBP", "USD"]:
            debit = debit.replace(code, "").strip()
            credit = credit.replace(code, "").strip()

        if not date_val or not desc:
            continue

        try:
            if debit:
                amount = -abs(float(debit))
            elif credit:
                amount = abs(float(credit))
            else:
                continue
        except ValueError:
            continue

        rows.append({
            "date": date_val,
            "description": desc,
            "amount": round(amount, 2),
            "reference": f"L{len(rows)+1:06d}",
        })
    return rows


def write_ledger(rows: list[dict], path: str):
    """Write ledger CSV."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "description", "amount", "reference", "category"])
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "date": r["date"],
                "description": r["description"],
                "amount": f"{r['amount']:.2f}",
                "reference": r.get("reference", ""),
                "category": r.get("category", random.choice(CATEGORIES)),
            })


def make_clean_ledger(bank_rows: list[dict]) -> list[dict]:
    """Perfect match — every transaction copied exactly."""
    return [dict(r, category=random.choice(CATEGORIES)) for r in bank_rows]


def make_error_ledger(bank_rows: list[dict]) -> dict:
    """Deliberate errors: ~3% removed, ~2% rounding, ~1.5% duplicates, ~1% wrong dates."""
    rows = [dict(r, category=random.choice(CATEGORIES)) for r in bank_rows]
    n = len(rows)
    indices = list(range(n))
    random.shuffle(indices)

    stats = {"removed": 0, "rounding": 0, "duplicates": 0, "wrong_dates": 0}

    # Remove ~3% (unmatched bank transactions)
    remove_count = max(1, int(n * 0.03))
    to_remove = set(indices[:remove_count])
    stats["removed"] = remove_count
    ptr = remove_count

    # Rounding diffs ~2%
    rounding_count = max(1, int(n * 0.02))
    for i in indices[ptr:ptr + rounding_count]:
        if i not in to_remove:
            offset = random.choice([0.01, -0.01, 0.02, -0.02])
            rows[i]["amount"] = round(rows[i]["amount"] + offset, 2)
            stats["rounding"] += 1
    ptr += rounding_count

    # Duplicates ~1.5%
    dup_count = max(1, int(n * 0.015))
    dups_to_insert = []
    for i in indices[ptr:ptr + dup_count]:
        if i not in to_remove:
            dups_to_insert.append(dict(rows[i]))
            stats["duplicates"] += 1
    ptr += dup_count

    # Wrong dates ~1%
    wrong_date_count = max(1, int(n * 0.01))
    for i in indices[ptr:ptr + wrong_date_count]:
        if i not in to_remove:
            try:
                dt = datetime.strptime(rows[i]["date"], "%Y-%m-%d")
                dt += timedelta(days=random.choice([-2, -1, 1, 2, 3]))
                rows[i]["date"] = dt.strftime("%Y-%m-%d")
                stats["wrong_dates"] += 1
            except ValueError:
                pass
    ptr += wrong_date_count

    # Build final list
    result = [r for idx, r in enumerate(rows) if idx not in to_remove]
    result.extend(dups_to_insert)
    random.shuffle(result)

    return {"rows": result, "stats": stats}


def make_stress_ledger(bank_rows: list[dict]) -> dict:
    """Stress: ~2% removed, ~3% mangled descriptions, ~2% missing references, ~1% odd date formats."""
    rows = [dict(r, category=random.choice(CATEGORIES)) for r in bank_rows]
    n = len(rows)
    indices = list(range(n))
    random.shuffle(indices)

    stats = {"removed": 0, "mangled_desc": 0, "missing_ref": 0, "odd_dates": 0}

    remove_count = max(1, int(n * 0.02))
    to_remove = set(indices[:remove_count])
    stats["removed"] = remove_count
    ptr = remove_count

    # Mangle descriptions ~3%
    mangle_count = max(1, int(n * 0.03))
    for i in indices[ptr:ptr + mangle_count]:
        if i not in to_remove:
            desc = rows[i]["description"]
            choice = random.randint(0, 3)
            if choice == 0:
                rows[i]["description"] = desc.upper()
            elif choice == 1:
                rows[i]["description"] = desc.lower()
            elif choice == 2:
                words = desc.split()
                if len(words) > 2:
                    rows[i]["description"] = " ".join(words[:2])
            else:
                rows[i]["description"] = desc.replace(" - ", " / ").replace(" ", "  ")
            stats["mangled_desc"] += 1
    ptr += mangle_count

    # Missing references ~2%
    missing_ref_count = max(1, int(n * 0.02))
    for i in indices[ptr:ptr + missing_ref_count]:
        if i not in to_remove:
            rows[i]["reference"] = ""
            stats["missing_ref"] += 1
    ptr += missing_ref_count

    # Odd date formats ~1%
    odd_date_count = max(1, int(n * 0.01))
    for i in indices[ptr:ptr + odd_date_count]:
        if i not in to_remove:
            try:
                dt = datetime.strptime(rows[i]["date"], "%Y-%m-%d")
                rows[i]["date"] = dt.strftime("%d/%m/%Y")
                stats["odd_dates"] += 1
            except ValueError:
                pass

    result = [r for idx, r in enumerate(rows) if idx not in to_remove]
    return {"rows": result, "stats": stats}


def make_fraud_ledger(bank_rows: list[dict]) -> dict:
    """Anomaly/fraud: mostly clean but inject suspicious transactions the engine should flag."""
    rows = [dict(r, category=random.choice(CATEGORIES)) for r in bank_rows]
    n = len(rows)
    indices = list(range(n))
    random.shuffle(indices)

    stats = {"removed": 0, "large_round_injected": 0, "same_day_dups": 0}

    # Remove ~1% so there are some unmatched
    remove_count = max(1, int(n * 0.01))
    to_remove = set(indices[:remove_count])
    stats["removed"] = remove_count
    ptr = remove_count

    # Inject large round amounts ~0.5% — replace existing amounts with suspicious values
    fraud_count = max(2, int(n * 0.005))
    for i in indices[ptr:ptr + fraud_count]:
        if i not in to_remove:
            rows[i]["amount"] = -random.choice([5000, 10000, 15000, 25000, 50000, 75000])
            rows[i]["description"] = random.choice([
                "Wire Transfer - Offshore Account",
                "Emergency Supplier Payment",
                "Director Loan Repayment",
                "Consultancy Fee - Unspecified",
                "Equipment Purchase - No PO",
            ])
            stats["large_round_injected"] += 1
    ptr += fraud_count

    # Same-day duplicate payments ~1%
    dup_count = max(2, int(n * 0.01))
    dups_to_insert = []
    for i in indices[ptr:ptr + dup_count]:
        if i not in to_remove:
            dup = dict(rows[i])
            dup["reference"] = f"DUP-{random.randint(1000,9999)}"
            dups_to_insert.append(dup)
            stats["same_day_dups"] += 1

    result = [r for idx, r in enumerate(rows) if idx not in to_remove]
    result.extend(dups_to_insert)
    random.shuffle(result)

    return {"rows": result, "stats": stats}


def make_mixed_ledger(bank_rows: list[dict]) -> dict:
    """Mixed: random combination of all error types."""
    rows = [dict(r, category=random.choice(CATEGORIES)) for r in bank_rows]
    n = len(rows)
    indices = list(range(n))
    random.shuffle(indices)

    stats = {"removed": 0, "rounding": 0, "duplicates": 0, "wrong_dates": 0,
             "mangled_desc": 0, "large_round": 0}

    # Remove ~2%
    remove_count = max(1, int(n * 0.02))
    to_remove = set(indices[:remove_count])
    stats["removed"] = remove_count
    ptr = remove_count

    # Rounding ~1.5%
    rounding_count = max(1, int(n * 0.015))
    for i in indices[ptr:ptr + rounding_count]:
        if i not in to_remove:
            rows[i]["amount"] = round(rows[i]["amount"] + random.choice([0.01, -0.01, 0.02, -0.02]), 2)
            stats["rounding"] += 1
    ptr += rounding_count

    # Wrong dates ~1%
    date_count = max(1, int(n * 0.01))
    for i in indices[ptr:ptr + date_count]:
        if i not in to_remove:
            try:
                dt = datetime.strptime(rows[i]["date"], "%Y-%m-%d")
                dt += timedelta(days=random.choice([-2, -1, 1, 2]))
                rows[i]["date"] = dt.strftime("%Y-%m-%d")
                stats["wrong_dates"] += 1
            except ValueError:
                pass
    ptr += date_count

    # Mangle descriptions ~1%
    mangle_count = max(1, int(n * 0.01))
    for i in indices[ptr:ptr + mangle_count]:
        if i not in to_remove:
            rows[i]["description"] = rows[i]["description"].upper()
            stats["mangled_desc"] += 1
    ptr += mangle_count

    # Inject suspicious amounts ~0.3%
    fraud_count = max(1, int(n * 0.003))
    for i in indices[ptr:ptr + fraud_count]:
        if i not in to_remove:
            rows[i]["amount"] = -random.choice([10000, 25000, 50000])
            rows[i]["description"] = "Unverified Payment - Flagged"
            stats["large_round"] += 1
    ptr += fraud_count

    # Duplicates ~1%
    dup_count = max(1, int(n * 0.01))
    dups = []
    for i in indices[ptr:ptr + dup_count]:
        if i not in to_remove:
            dups.append(dict(rows[i]))
            stats["duplicates"] += 1

    result = [r for idx, r in enumerate(rows) if idx not in to_remove]
    result.extend(dups)
    random.shuffle(result)

    return {"rows": result, "stats": stats}


def main():
    print("=" * 80)
    print("  Generating TestCSV Ledger Files (LEDGER_01 … LEDGER_56)")
    print("=" * 80)

    for n in range(1, 57):
        bank_path = os.path.join(SRC_DIR, f"FILE_{n:02d}.csv")
        ledger_path = os.path.join(OUT_DIR, f"LEDGER_{n:02d}.csv")

        if not os.path.isfile(bank_path):
            print(f"  FILE_{n:02d}  SKIP  (not found)")
            continue

        bank_rows = read_bank_csv(bank_path)
        if not bank_rows:
            print(f"  FILE_{n:02d}  SKIP  (0 rows parsed)")
            continue

        if 1 <= n <= 10:
            # Clean
            ledger_rows = make_clean_ledger(bank_rows)
            write_ledger(ledger_rows, ledger_path)
            print(f"  FILE_{n:02d} -> LEDGER_{n:02d}  CLEAN        bank={len(bank_rows):4d}  ledger={len(ledger_rows):4d}")

        elif 11 <= n <= 20:
            # Deliberate errors
            result = make_error_ledger(bank_rows)
            write_ledger(result["rows"], ledger_path)
            s = result["stats"]
            print(f"  FILE_{n:02d} -> LEDGER_{n:02d}  ERRORS       bank={len(bank_rows):4d}  ledger={len(result['rows']):4d}  "
                  f"removed={s['removed']}  rounding={s['rounding']}  dups={s['duplicates']}  wrong_dates={s['wrong_dates']}")

        elif 21 <= n <= 30:
            # Stress
            result = make_stress_ledger(bank_rows)
            write_ledger(result["rows"], ledger_path)
            s = result["stats"]
            print(f"  FILE_{n:02d} -> LEDGER_{n:02d}  STRESS       bank={len(bank_rows):4d}  ledger={len(result['rows']):4d}  "
                  f"removed={s['removed']}  mangled={s['mangled_desc']}  no_ref={s['missing_ref']}  odd_dates={s['odd_dates']}")

        elif 31 <= n <= 40:
            # Fraud
            result = make_fraud_ledger(bank_rows)
            write_ledger(result["rows"], ledger_path)
            s = result["stats"]
            print(f"  FILE_{n:02d} -> LEDGER_{n:02d}  FRAUD        bank={len(bank_rows):4d}  ledger={len(result['rows']):4d}  "
                  f"removed={s['removed']}  large_round={s['large_round_injected']}  same_day_dups={s['same_day_dups']}")

        elif 41 <= n <= 56:
            # Mixed
            result = make_mixed_ledger(bank_rows)
            write_ledger(result["rows"], ledger_path)
            s = result["stats"]
            print(f"  FILE_{n:02d} -> LEDGER_{n:02d}  MIXED        bank={len(bank_rows):4d}  ledger={len(result['rows']):4d}  "
                  f"removed={s['removed']}  rounding={s['rounding']}  dups={s['duplicates']}  dates={s['wrong_dates']}  "
                  f"mangled={s['mangled_desc']}  fraud={s['large_round']}")

    print(f"\n  Done. Ledger files saved to: {os.path.abspath(OUT_DIR)}")


if __name__ == "__main__":
    main()

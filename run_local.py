"""
Local test runner for the Zinc Systems Bank Reconciliation Agent.

Preprocesses the Brennan & Sons data bundle into the engine's expected format,
runs reconciliation, and prints results.

TestCSV suite (FILE_01.csv … FILE_56.csv): bank-export style fixtures grouped by
number range. Each file is a single bank statement CSV; full reconciliation still
requires a paired ledger — use ``testcsv`` mode to smoke-test preprocessing only.
"""

import argparse
import csv
import os
import re
import sys

from app.services.reconciliation_engine import ReconciliationEngine

BUNDLE_DIR = os.path.join(os.path.dirname(__file__), "brennan_sons_generated_data_bundle")
TEST_CSV_DIR = os.path.join(os.path.dirname(__file__), "TestCSV")

# Ranges match FILE_NN numbering: what each band exercises and why it matters.
TEST_CSV_CATEGORIES = (
    (1, 10, "Clean Data", "Baseline: perfect data. Expect a clean 100% matched report when paired with a correct ledger."),
    (11, 20, "Deliberate Errors", "Accuracy: real bookkeeping mistakes in normal data (unmatched, rounding, duplicates, wrong dates)."),
    (21, 30, "Stress & Edge Cases", "Resilience: broken/weird SME exports (special characters, missing fields, wrong currency, odd formats)."),
    (31, 40, "Anomaly & Fraud Detection", "Security: suspicious rows hidden in normal traffic (round thousands, duplicate same-day, foreign accounts)."),
    (41, 56, "Mixed Everything", "Production simulation: all issue types combined; passing all indicates readiness for real client data."),
)


def test_csv_category(file_num: int) -> tuple[str, str]:
    """Return (title, rationale) for a 1-based FILE index."""
    for lo, hi, title, rationale in TEST_CSV_CATEGORIES:
        if lo <= file_num <= hi:
            return title, rationale
    return "Unknown", "No category defined for this file number."


def run_test_csv_preprocess_smoke(output_dir: str) -> list[tuple[int, bool, str, int]]:
    """
    For each FILE_01 … FILE_56 under TestCSV, run bank preprocess only.
    Returns list of (file_num, ok, message, row_count).
    """
    os.makedirs(output_dir, exist_ok=True)
    results: list[tuple[int, bool, str, int]] = []

    for n in range(1, 57):
        path = os.path.join(TEST_CSV_DIR, f"FILE_{n:02d}.csv")
        if not os.path.isfile(path):
            results.append((n, False, f"missing {path}", 0))
            continue
        out = os.path.join(output_dir, f"testcsv_bank_FILE_{n:02d}.csv")
        try:
            preprocess_bank_statement(path, out)
            with open(out, "r", encoding="utf-8") as f:
                row_count = sum(1 for _ in f) - 1  # minus header
            if row_count < 0:
                row_count = 0
            results.append((n, True, "ok", row_count))
        except Exception as e:
            results.append((n, False, str(e), 0))

    return results

def _clean_amount(val: str) -> str:
    """Strip currency prefixes/symbols and whitespace from amount strings."""
    val = val.strip()
    # Remove currency codes like 'EUR', 'GBP', 'USD' and symbols like '€', '£', '$'
    val = re.sub(r'^[A-Z]{3}\s*', '', val)
    val = val.replace('€', '').replace('£', '').replace('$', '').strip()
    return val


def preprocess_bank_statement(input_path: str, output_path: str) -> None:
    """Convert various bank statement CSV formats into the engine's expected format.

    Expected output: date,description,amount,balance,reference
    """
    with open(input_path, "r", encoding="utf-8") as f:
        raw_lines = f.readlines()

    # Detect and skip metadata header rows (lines before the actual CSV header)
    header_idx = 0
    for i, line in enumerate(raw_lines):
        stripped = line.strip().lower()
        if not stripped:
            continue
        # Look for the row that contains column-like headers
        if any(kw in stripped for kw in ["date,", "transaction_date,", "date,"]):
            header_idx = i
            break

    # Parse from the real header
    reader = csv.DictReader(raw_lines[header_idx:])
    fieldnames = [f.strip().lower() for f in reader.fieldnames]

    rows = []
    for raw_row in reader:
        # Normalise keys
        row = {k.strip().lower(): v.strip() if v else "" for k, v in raw_row.items()}

        # Extract date
        date_val = row.get("date") or row.get("transaction_date") or ""

        # Extract description
        desc = row.get("description") or ""

        # Extract amount (handle separate debit/credit columns)
        if "amount" in row and row["amount"]:
            amount = float(_clean_amount(row["amount"]).replace(",", ""))
        elif "debit_eur" in row or "credit_eur" in row:
            debit = _clean_amount(row.get("debit_eur", "")).replace(",", "")
            credit = _clean_amount(row.get("credit_eur", "")).replace(",", "")
            if debit and debit != "":
                amount = -abs(float(debit))
            elif credit and credit != "":
                amount = abs(float(credit))
            else:
                continue
        elif "debit" in row or "credit" in row:
            debit = _clean_amount(row.get("debit", "")).replace(",", "")
            credit = _clean_amount(row.get("credit", "")).replace(",", "")
            if debit and debit != "":
                amount = -abs(float(debit))
            elif credit and credit != "":
                amount = abs(float(credit))
            else:
                continue
        else:
            continue

        # Extract balance
        balance = row.get("balance_eur") or row.get("balance") or "0"
        balance = _clean_amount(balance).replace(",", "")

        # Extract reference
        reference = row.get("reference") or ""

        if not date_val or not desc:
            continue

        rows.append({
            "date": date_val,
            "description": desc,
            "amount": f"{amount:.2f}",
            "balance": balance,
            "reference": reference,
        })

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "description", "amount", "balance", "reference"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"  Bank: {len(rows)} transactions preprocessed")


def preprocess_ledger(input_path: str, output_path: str) -> None:
    """Convert various ledger CSV formats into the engine's expected format.

    Expected output: date,description,amount,reference,category
    """
    with open(input_path, "r", encoding="utf-8") as f:
        raw_lines = f.readlines()

    # Detect and skip metadata header rows
    header_idx = 0
    for i, line in enumerate(raw_lines):
        stripped = line.strip().lower()
        if not stripped:
            continue
        if any(kw in stripped for kw in ["date,", "entry_date,"]):
            header_idx = i
            break

    reader = csv.DictReader(raw_lines[header_idx:])

    rows = []
    for raw_row in reader:
        row = {k.strip().lower(): v.strip() if v else "" for k, v in raw_row.items()}

        # Extract date
        date_val = row.get("date") or row.get("entry_date") or row.get("transaction_date") or ""

        # Extract description
        desc = row.get("description") or row.get("supplier_or_customer") or ""

        # Extract amount
        if "amount" in row and row["amount"]:
            amount = float(_clean_amount(row["amount"]).replace(",", ""))
        elif "debit_eur" in row or "credit_eur" in row:
            debit = _clean_amount(row.get("debit_eur", "")).replace(",", "")
            credit = _clean_amount(row.get("credit_eur", "")).replace(",", "")
            if debit and debit != "":
                amount = -abs(float(debit))
            elif credit and credit != "":
                amount = abs(float(credit))
            else:
                continue
        elif "debit" in row or "credit" in row:
            debit = _clean_amount(row.get("debit", "")).replace(",", "")
            credit = _clean_amount(row.get("credit", "")).replace(",", "")
            if debit and debit != "":
                amount = -abs(float(debit))
            elif credit and credit != "":
                amount = abs(float(credit))
            else:
                continue
        else:
            continue

        # Extract reference
        reference = row.get("reference") or ""

        # Extract category
        category = row.get("nominal_code") or row.get("category") or row.get("status") or ""

        if not date_val or not desc:
            continue

        rows.append({
            "date": date_val,
            "description": desc,
            "amount": f"{amount:.2f}",
            "reference": reference,
            "category": category,
        })

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "description", "amount", "reference", "category"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"  Ledger: {len(rows)} transactions preprocessed")


def run_test(name: str, bank_file: str, ledger_file: str, output_dir: str):
    """Run a single reconciliation test and print results."""
    print(f"\n{'='*70}")
    print(f"  TEST: {name}")
    print(f"{'='*70}")

    bank_path = os.path.join(BUNDLE_DIR, bank_file)
    ledger_path = os.path.join(BUNDLE_DIR, ledger_file)

    # Preprocess into engine format
    safe_name = name.replace(" ", "_").replace("/", "_").replace("(", "").replace(")", "")
    bank_out = os.path.join(output_dir, f"bank_{safe_name}.csv")
    ledger_out = os.path.join(output_dir, f"ledger_{safe_name}.csv")

    preprocess_bank_statement(bank_path, bank_out)
    preprocess_ledger(ledger_path, ledger_out)

    # Run reconciliation
    engine = ReconciliationEngine()
    result = engine.run_reconciliation(bank_out, ledger_out, output_dir)

    # Print results
    print(f"\n  Status:       {result.run.status}")
    print(f"  Success:      {result.success}")
    print(f"  Bank Txns:    {result.run.total_bank_transactions}")
    print(f"  Ledger Txns:  {result.run.total_ledger_transactions}")
    print(f"  Matched:      {result.run.matched}")
    print(f"  Fuzzy:        {result.run.fuzzy_matched}")
    print(f"  Escalated:    {result.run.escalated}")
    print(f"  Auto-Fixed:   {result.run.auto_fixed}")

    if result.error:
        print(f"\n  ERROR: {result.error}")

    if result.notification_text:
        print(f"\n  CLIENT NOTIFICATION:")
        for line in result.notification_text.split("\n"):
            print(f"    {line}")

    if result.report_path:
        print(f"\n  Report:    {result.report_path}")
    if result.audit_log_path:
        print(f"  Audit Log: {result.audit_log_path}")

    return result


def _run_test_csv_smoke(output_dir: str) -> None:
    """Print category taxonomy and preprocess every TestCSV bank file."""
    print("=" * 70)
    print("  ZINC SYSTEMS - TestCSV preprocess smoke (FILE_01 .. FILE_56)")
    print(f"  Folder: {os.path.abspath(TEST_CSV_DIR)}")
    print("=" * 70)
    print("\n  Categories (file numbers -> what they test):\n")
    for lo, hi, title, rationale in TEST_CSV_CATEGORIES:
        print(f"    {lo:02d}-{hi:02d}  {title}")
        print(f"           {rationale}\n")

    smoke_out = os.path.join(output_dir, "testcsv_preprocessed")
    os.makedirs(smoke_out, exist_ok=True)
    results = run_test_csv_preprocess_smoke(smoke_out)

    print("=" * 70)
    print("  PREPROCESS RESULTS")
    print("=" * 70)
    last_title: str | None = None
    for n, ok, msg, rows in results:
        title, _ = test_csv_category(n)
        if title != last_title:
            print(f"\n  --- {title} ---")
            last_title = title
        status = "OK" if ok else "FAIL"
        print(f"  FILE_{n:02d}  {status:4s}  rows={rows:5d}  {msg}")

    ok_count = sum(1 for r in results if r[1])
    print(f"\n  Total: {ok_count}/56 preprocess succeeded.")
    print(f"  Output: {os.path.abspath(smoke_out)}")


def _run_brennan_suite(output_dir: str) -> None:
    print("=" * 70)
    print("  ZINC SYSTEMS - Bank Reconciliation Agent - Local Test Run")
    print("  Data: Brennan & Sons Hardware Ltd - March 2026")
    print("=" * 70)

    # Test 1: 40-transaction bank vs ledger with errors
    r1 = run_test(
        "40tx with errors",
        "01_brennan_sons_aib_bank_statement_march_2026_40tx.csv",
        "02_brennan_sons_internal_ledger_march_2026_40tx_with_errors.csv",
        output_dir,
    )

    # Test 2: 200-transaction bank vs ledger with errors
    r2 = run_test(
        "200tx with errors",
        "03_brennan_sons_aib_bank_statement_march_2026_200tx.csv",
        "04_brennan_sons_internal_ledger_march_2026_200tx_with_errors.csv",
        output_dir,
    )

    # Test 3: Stress test bank vs 200tx ledger
    # This is a different bank dataset so many transactions won't match.
    # The anomaly gate will correctly halt - demonstrating wrong-file detection.
    r3 = run_test(
        "stress test (wrong file detection)",
        "05_stress_test_bank_reconciliation_march_2026_200tx.csv",
        "04_brennan_sons_internal_ledger_march_2026_200tx_with_errors.csv",
        output_dir,
    )

    # Test 4: High volume clean bank vs 200tx ledger
    # Different bank data - anomaly gate fires correctly.
    r4 = run_test(
        "high volume clean (wrong file detection)",
        "06_high_volume_clean_bank_statement_march_2026_200tx.csv",
        "04_brennan_sons_internal_ledger_march_2026_200tx_with_errors.csv",
        output_dir,
    )

    # Test 5: Anomaly and fraud flags bank vs 200tx ledger
    # Contains suspicious transactions - anomaly gate fires on mismatch.
    r5 = run_test(
        "anomaly/fraud flags (wrong file detection)",
        "07_anomaly_and_fraud_flag_bank_transactions_march_2026_200tx.csv",
        "04_brennan_sons_internal_ledger_march_2026_200tx_with_errors.csv",
        output_dir,
    )

    # Summary
    print(f"\n{'='*70}")
    print("  SUMMARY")
    print(f"{'='*70}")
    results = [
        ("40tx with errors", r1),
        ("200tx with errors", r2),
        ("stress test (wrong file)", r3),
        ("high volume (wrong file)", r4),
        ("anomaly/fraud (wrong file)", r5),
    ]
    for name, r in results:
        status = "PASS" if r.success else ("HALTED" if r.run.status == "HALTED" else "FAIL")
        print(f"  {name:30s}  {status:8s}  matched={r.run.matched:3d}  "
              f"escalated={r.run.escalated:3d}  fixed={r.run.auto_fixed:2d}")

    print(f"\n  Output files in: {os.path.abspath(output_dir)}")


def main():
    parser = argparse.ArgumentParser(description="Local runner for Zinc Bank Reconciliation Agent.")
    parser.add_argument(
        "suite",
        nargs="?",
        default="brennan",
        choices=("brennan", "testcsv"),
        help="brennan: full reconciliation on bundle; testcsv: preprocess smoke on TestCSV/FILE_01-56.",
    )
    args = parser.parse_args()

    output_dir = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(output_dir, exist_ok=True)

    if args.suite == "testcsv":
        _run_test_csv_smoke(output_dir)
    else:
        _run_brennan_suite(output_dir)


if __name__ == "__main__":
    main()

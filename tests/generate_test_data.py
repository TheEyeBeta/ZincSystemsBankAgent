#!/usr/bin/env python3
"""
Generate synthetic test data for the Zinc Systems Bank Reconciliation Agent.

Company: Brennan & Sons Hardware Ltd
Industry: Hardware retail, Dublin, Ireland
Bank: AIB (Allied Irish Banks), single current account
Accounting software: Xero (simulated via CSV)
Period: March 2026
Currency: EUR

Test scenarios:
  T01 - Perfect match (~20 transactions)
  T02 - Unmatched bank transactions (5 bank-only entries)
  T03 - Rounding differences (3 transactions with 0.01 cent diff)
  T04 - Fuzzy date match (1 transaction with 2-day date gap)
  T05 - Duplicate in ledger (duplicate ledger entry)
  T06 - Wrong date format (DD/MM/YYYY in bank CSV)
  T07 - Empty bank file (headers only)
  T08 - Suspicious large debit (unmatched debit > 500 EUR)
  T09 - Wrong file (>50% unmatched — completely different data)
  T10 - Clean run after failure (perfect match, same as T01)

Bank CSV columns : date, description, amount, balance, reference
Ledger CSV columns: date, description, amount, reference, category

Usage:
    python generate_test_data.py          # writes to ./test_data/
    python generate_test_data.py <dir>    # writes to <dir>
"""

from __future__ import annotations

import csv
import os
import sys
from pathlib import Path
from typing import NamedTuple


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class BankRow(NamedTuple):
    date: str
    description: str
    amount: str
    balance: str
    reference: str


class LedgerRow(NamedTuple):
    date: str
    description: str
    amount: str
    reference: str
    category: str


BANK_HEADER = ["date", "description", "amount", "balance", "reference"]
LEDGER_HEADER = ["date", "description", "amount", "reference", "category"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_csv(path: Path, header: list[str], rows: list[tuple]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        for row in rows:
            writer.writerow(row)


def _running_balance(rows: list[BankRow], opening: float = 14_250.00) -> list[BankRow]:
    """Re-compute running balance for a list of BankRows."""
    bal = opening
    out: list[BankRow] = []
    for r in rows:
        bal = round(bal + float(r.amount), 2)
        out.append(r._replace(balance=f"{bal:.2f}"))
    return out


# ---------------------------------------------------------------------------
# T01 — Perfect match (~20 transactions)
# ---------------------------------------------------------------------------

def _t01_data() -> tuple[list[BankRow], list[LedgerRow]]:
    txns = [
        ("2026-03-02", "Chadwicks Group - Timber delivery",      "-1245.60", "BRN-2603-001", "Cost of Goods Sold"),
        ("2026-03-02", "POS Terminal - Daily takings",             "3420.15", "BRN-2603-002", "Sales Revenue"),
        ("2026-03-03", "Electric Ireland - Monthly bill",          "-312.40", "BRN-2603-003", "Utilities"),
        ("2026-03-04", "Bord Gais Energy - Gas bill",             "-187.55", "BRN-2603-004", "Utilities"),
        ("2026-03-05", "Wages - Week 9",                         "-4860.00", "BRN-2603-005", "Wages & Salaries"),
        ("2026-03-06", "POS Terminal - Daily takings",             "2785.30", "BRN-2603-006", "Sales Revenue"),
        ("2026-03-07", "Dulux Paints Ireland - Stock",            "-890.20", "BRN-2603-007", "Cost of Goods Sold"),
        ("2026-03-09", "Revenue Commissioners - VAT Q1",         "-2150.00", "BRN-2603-008", "Tax"),
        ("2026-03-10", "POS Terminal - Daily takings",             "4115.90", "BRN-2603-009", "Sales Revenue"),
        ("2026-03-11", "Grafton Merchanting - Plumbing stock",    "-756.80", "BRN-2603-010", "Cost of Goods Sold"),
        ("2026-03-12", "Wages - Week 10",                        "-4860.00", "BRN-2603-011", "Wages & Salaries"),
        ("2026-03-13", "POS Terminal - Daily takings",             "3680.45", "BRN-2603-012", "Sales Revenue"),
        ("2026-03-14", "Vodafone Ireland - Broadband",            "-89.99",  "BRN-2603-013", "Telecommunications"),
        ("2026-03-16", "O'Brien Plant Hire - Equipment rental",   "-425.00", "BRN-2603-014", "Equipment Rental"),
        ("2026-03-17", "POS Terminal - Daily takings",             "2950.60", "BRN-2603-015", "Sales Revenue"),
        ("2026-03-18", "Hevac Ltd - Heating supplies",            "-634.10", "BRN-2603-016", "Cost of Goods Sold"),
        ("2026-03-19", "Wages - Week 11",                        "-4860.00", "BRN-2603-017", "Wages & Salaries"),
        ("2026-03-20", "POS Terminal - Daily takings",             "5230.80", "BRN-2603-018", "Sales Revenue"),
        ("2026-03-23", "An Post - Postage & packaging",           "-45.50",  "BRN-2603-019", "Office Expenses"),
        ("2026-03-25", "AIB Merchant Services - Card fees",       "-127.30", "BRN-2603-020", "Bank Charges"),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []
    for date, desc, amt, ref, cat in txns:
        bank.append(BankRow(date, desc, amt, "0.00", ref))
        ledger.append(LedgerRow(date, desc, amt, ref, cat))

    bank = _running_balance(bank)
    return bank, ledger


# ---------------------------------------------------------------------------
# T02 — Unmatched bank transactions (5 bank-only)
# ---------------------------------------------------------------------------

def _t02_data() -> tuple[list[BankRow], list[LedgerRow]]:
    shared = [
        ("2026-03-02", "POS Terminal - Daily takings",            "2810.50", "BRN-2603-101", "Sales Revenue"),
        ("2026-03-03", "Chadwicks Group - Cement delivery",      "-567.30", "BRN-2603-102", "Cost of Goods Sold"),
        ("2026-03-04", "Wages - Week 9",                        "-4860.00", "BRN-2603-103", "Wages & Salaries"),
        ("2026-03-06", "POS Terminal - Daily takings",            "3190.20", "BRN-2603-104", "Sales Revenue"),
        ("2026-03-09", "Dulux Paints Ireland - Stock",           "-1120.40", "BRN-2603-105", "Cost of Goods Sold"),
        ("2026-03-10", "POS Terminal - Daily takings",            "4520.75", "BRN-2603-106", "Sales Revenue"),
        ("2026-03-11", "Wages - Week 10",                       "-4860.00", "BRN-2603-107", "Wages & Salaries"),
        ("2026-03-13", "POS Terminal - Daily takings",            "2670.60", "BRN-2603-108", "Sales Revenue"),
        ("2026-03-16", "Electric Ireland - Monthly bill",         "-298.75", "BRN-2603-109", "Utilities"),
        ("2026-03-18", "POS Terminal - Daily takings",            "3845.90", "BRN-2603-110", "Sales Revenue"),
    ]

    # Five bank-only entries (not in ledger)
    bank_only = [
        ("2026-03-05", "AIB - Standing order correction",        "-50.00",  "BRN-2603-151", ""),
        ("2026-03-07", "Direct Debit - Irish Water",             "-78.20",  "BRN-2603-152", ""),
        ("2026-03-12", "Bank charge - Unpaid cheque fee",        "-15.00",  "BRN-2603-153", ""),
        ("2026-03-17", "Transfer In - M. Brennan",               "500.00",  "BRN-2603-154", ""),
        ("2026-03-20", "Card refund - Amazon Business",           "34.99",  "BRN-2603-155", ""),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []

    all_bank = shared + bank_only
    all_bank.sort(key=lambda x: x[0])

    for date, desc, amt, ref, cat in all_bank:
        bank.append(BankRow(date, desc, amt, "0.00", ref))
    for date, desc, amt, ref, cat in shared:
        ledger.append(LedgerRow(date, desc, amt, ref, cat))

    bank = _running_balance(bank, 8500.00)
    return bank, ledger


# ---------------------------------------------------------------------------
# T03 — Rounding differences (3 x EUR 0.01)
# ---------------------------------------------------------------------------

def _t03_data() -> tuple[list[BankRow], list[LedgerRow]]:
    # Pairs: (bank_amt, ledger_amt) — differ by 0.01
    txns = [
        ("2026-03-02", "POS Terminal - Daily takings",     "2654.30",  "2654.31",  "BRN-2603-201", "Sales Revenue"),
        ("2026-03-04", "Chadwicks Group - Nails & screws", "-438.15",  "-438.14",  "BRN-2603-202", "Cost of Goods Sold"),
        ("2026-03-06", "Hennessy Timber - Decking order",  "-1102.49", "-1102.50", "BRN-2603-203", "Cost of Goods Sold"),
        # Exact matches
        ("2026-03-03", "Electric Ireland - Monthly bill",  "-287.60",  "-287.60",  "BRN-2603-204", "Utilities"),
        ("2026-03-05", "Wages - Week 9",                  "-4860.00", "-4860.00",  "BRN-2603-205", "Wages & Salaries"),
        ("2026-03-07", "POS Terminal - Daily takings",      "3912.80",  "3912.80",  "BRN-2603-206", "Sales Revenue"),
        ("2026-03-09", "POS Terminal - Daily takings",      "2785.45",  "2785.45",  "BRN-2603-207", "Sales Revenue"),
        ("2026-03-10", "Grafton Merchanting - Pipe stock",  "-521.30",  "-521.30",  "BRN-2603-208", "Cost of Goods Sold"),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []
    for date, desc, b_amt, l_amt, ref, cat in txns:
        bank.append(BankRow(date, desc, b_amt, "0.00", ref))
        ledger.append(LedgerRow(date, desc, l_amt, ref, cat))

    bank = _running_balance(bank, 11000.00)
    return bank, ledger


# ---------------------------------------------------------------------------
# T04 — Fuzzy date match (1 txn with 2-day gap, same amount)
# ---------------------------------------------------------------------------

def _t04_data() -> tuple[list[BankRow], list[LedgerRow]]:
    bank_rows = [
        ("2026-03-02", "POS Terminal - Daily takings",            "3150.60", "BRN-2603-301", "Sales Revenue"),
        ("2026-03-04", "Chadwicks Group - General stock",        "-870.25", "BRN-2603-302", "Cost of Goods Sold"),
        ("2026-03-05", "Wages - Week 9",                        "-4860.00", "BRN-2603-303", "Wages & Salaries"),
        # This one is dated 2026-03-10 in bank but 2026-03-12 in ledger
        ("2026-03-10", "Topline - Trade counter purchase",       "-245.80", "BRN-2603-304", "Cost of Goods Sold"),
        ("2026-03-11", "POS Terminal - Daily takings",            "4620.90", "BRN-2603-305", "Sales Revenue"),
        ("2026-03-13", "Electric Ireland - Monthly bill",         "-301.10", "BRN-2603-306", "Utilities"),
    ]

    ledger_rows = [
        ("2026-03-02", "POS Terminal - Daily takings",            "3150.60", "BRN-2603-301", "Sales Revenue"),
        ("2026-03-04", "Chadwicks Group - General stock",        "-870.25", "BRN-2603-302", "Cost of Goods Sold"),
        ("2026-03-05", "Wages - Week 9",                        "-4860.00", "BRN-2603-303", "Wages & Salaries"),
        # Fuzzy date: 2 days later than bank
        ("2026-03-12", "Topline - Trade counter purchase",       "-245.80", "BRN-2603-304", "Cost of Goods Sold"),
        ("2026-03-11", "POS Terminal - Daily takings",            "4620.90", "BRN-2603-305", "Sales Revenue"),
        ("2026-03-13", "Electric Ireland - Monthly bill",         "-301.10", "BRN-2603-306", "Utilities"),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []
    for date, desc, amt, ref, cat in bank_rows:
        bank.append(BankRow(date, desc, amt, "0.00", ref))
    for date, desc, amt, ref, cat in ledger_rows:
        ledger.append(LedgerRow(date, desc, amt, ref, cat))

    bank = _running_balance(bank, 9800.00)
    return bank, ledger


# ---------------------------------------------------------------------------
# T05 — Duplicate in ledger
# ---------------------------------------------------------------------------

def _t05_data() -> tuple[list[BankRow], list[LedgerRow]]:
    txns = [
        ("2026-03-02", "POS Terminal - Daily takings",         "2940.15", "BRN-2603-401", "Sales Revenue"),
        ("2026-03-03", "Kilsaran Concrete - Block delivery",  "-1580.00", "BRN-2603-402", "Cost of Goods Sold"),
        ("2026-03-05", "Wages - Week 9",                      "-4860.00", "BRN-2603-403", "Wages & Salaries"),
        ("2026-03-06", "POS Terminal - Daily takings",          "3675.80", "BRN-2603-404", "Sales Revenue"),
        ("2026-03-09", "Wavin Ireland - Pipe fittings",        "-412.30", "BRN-2603-405", "Cost of Goods Sold"),
        ("2026-03-10", "POS Terminal - Daily takings",          "2890.55", "BRN-2603-406", "Sales Revenue"),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []
    for date, desc, amt, ref, cat in txns:
        bank.append(BankRow(date, desc, amt, "0.00", ref))
        ledger.append(LedgerRow(date, desc, amt, ref, cat))

    # Duplicate: repeat the Kilsaran entry in the ledger
    ledger.insert(2, LedgerRow("2026-03-03", "Kilsaran Concrete - Block delivery",
                                "-1580.00", "BRN-2603-402", "Cost of Goods Sold"))

    bank = _running_balance(bank, 12200.00)
    return bank, ledger


# ---------------------------------------------------------------------------
# T06 — Wrong date format (DD/MM/YYYY in bank)
# ---------------------------------------------------------------------------

def _t06_data() -> tuple[list[BankRow], list[LedgerRow]]:
    txns = [
        ("2026-03-02", "POS Terminal - Daily takings",           "3210.40", "BRN-2603-501", "Sales Revenue"),
        ("2026-03-05", "Chadwicks Group - Plywood sheets",      "-965.70", "BRN-2603-502", "Cost of Goods Sold"),
        ("2026-03-07", "Wages - Week 9",                       "-4860.00", "BRN-2603-503", "Wages & Salaries"),
        ("2026-03-10", "POS Terminal - Daily takings",           "4780.25", "BRN-2603-504", "Sales Revenue"),
        ("2026-03-12", "Bord Gais Energy - Gas bill",           "-198.30", "BRN-2603-505", "Utilities"),
        ("2026-03-14", "POS Terminal - Daily takings",           "2560.90", "BRN-2603-506", "Sales Revenue"),
        ("2026-03-17", "Dulux Paints Ireland - Stock",          "-734.55", "BRN-2603-507", "Cost of Goods Sold"),
        ("2026-03-19", "Wages - Week 11",                      "-4860.00", "BRN-2603-508", "Wages & Salaries"),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []
    for date_iso, desc, amt, ref, cat in txns:
        # Convert YYYY-MM-DD to DD/MM/YYYY for bank
        y, m, d = date_iso.split("-")
        dd_mm_yyyy = f"{d}/{m}/{y}"
        bank.append(BankRow(dd_mm_yyyy, desc, amt, "0.00", ref))
        ledger.append(LedgerRow(date_iso, desc, amt, ref, cat))

    # Recompute balance (dates are DD/MM/YYYY but balance logic is positional)
    bal = 10500.00
    rebalanced: list[BankRow] = []
    for r in bank:
        bal = round(bal + float(r.amount), 2)
        rebalanced.append(r._replace(balance=f"{bal:.2f}"))
    return rebalanced, ledger


# ---------------------------------------------------------------------------
# T07 — Empty bank file (headers only)
# ---------------------------------------------------------------------------

def _t07_data() -> tuple[list[BankRow], list[LedgerRow]]:
    ledger = [
        LedgerRow("2026-03-02", "POS Terminal - Daily takings",       "2450.60", "BRN-2603-601", "Sales Revenue"),
        LedgerRow("2026-03-04", "Chadwicks Group - Adhesives",       "-312.80", "BRN-2603-602", "Cost of Goods Sold"),
        LedgerRow("2026-03-05", "Wages - Week 9",                   "-4860.00", "BRN-2603-603", "Wages & Salaries"),
        LedgerRow("2026-03-09", "POS Terminal - Daily takings",       "3890.15", "BRN-2603-604", "Sales Revenue"),
    ]
    return [], ledger


# ---------------------------------------------------------------------------
# T08 — Suspicious large debit (unmatched > EUR 500)
# ---------------------------------------------------------------------------

def _t08_data() -> tuple[list[BankRow], list[LedgerRow]]:
    shared = [
        ("2026-03-02", "POS Terminal - Daily takings",          "3540.80", "BRN-2603-701", "Sales Revenue"),
        ("2026-03-04", "Chadwicks Group - Insulation stock",   "-1230.45", "BRN-2603-702", "Cost of Goods Sold"),
        ("2026-03-05", "Wages - Week 9",                      "-4860.00", "BRN-2603-703", "Wages & Salaries"),
        ("2026-03-09", "POS Terminal - Daily takings",          "4125.60", "BRN-2603-704", "Sales Revenue"),
        ("2026-03-11", "Grafton Merchanting - Radiators",      "-876.30", "BRN-2603-705", "Cost of Goods Sold"),
        ("2026-03-13", "POS Terminal - Daily takings",          "2980.45", "BRN-2603-706", "Sales Revenue"),
    ]

    # Suspicious large debit — bank only, not in ledger
    suspicious = ("2026-03-15", "Transfer Out - Unknown Payee", "-8750.00", "BRN-2603-799", "")

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []

    all_bank = shared + [suspicious]
    all_bank.sort(key=lambda x: x[0])

    for date, desc, amt, ref, cat in all_bank:
        bank.append(BankRow(date, desc, amt, "0.00", ref))
    for date, desc, amt, ref, cat in shared:
        ledger.append(LedgerRow(date, desc, amt, ref, cat))

    bank = _running_balance(bank, 15000.00)
    return bank, ledger


# ---------------------------------------------------------------------------
# T09 — Wrong file (>50% unmatched, completely different data)
# ---------------------------------------------------------------------------

def _t09_data() -> tuple[list[BankRow], list[LedgerRow]]:
    # Bank: Brennan & Sons Hardware transactions
    bank_txns = [
        ("2026-03-02", "POS Terminal - Daily takings",         "2680.30", "BRN-2603-801"),
        ("2026-03-04", "Chadwicks Group - Sand & gravel",     "-445.60", "BRN-2603-802"),
        ("2026-03-05", "Wages - Week 9",                     "-4860.00", "BRN-2603-803"),
        ("2026-03-09", "POS Terminal - Daily takings",         "3790.15", "BRN-2603-804"),
        ("2026-03-11", "Dulux Paints Ireland - Stock",        "-920.80", "BRN-2603-805"),
        ("2026-03-13", "POS Terminal - Daily takings",         "4150.90", "BRN-2603-806"),
        ("2026-03-16", "Electric Ireland - Monthly bill",      "-305.40", "BRN-2603-807"),
        ("2026-03-18", "POS Terminal - Daily takings",         "2840.55", "BRN-2603-808"),
    ]

    # Ledger: completely different company — a cafe
    ledger_txns = [
        ("2026-03-01", "Sysco Ireland - Food supplies",        "-1890.30", "MCF-2603-001", "Cost of Goods Sold"),
        ("2026-03-02", "Till Takings - Cafe",                   "1245.60", "MCF-2603-002", "Sales Revenue"),
        ("2026-03-03", "Musgrave MarketPlace - Beverages",      "-567.80", "MCF-2603-003", "Cost of Goods Sold"),
        ("2026-03-05", "Wages - Kitchen staff",                "-3200.00", "MCF-2603-004", "Wages & Salaries"),
        ("2026-03-06", "Till Takings - Cafe",                   "1380.45", "MCF-2603-005", "Sales Revenue"),
        ("2026-03-09", "Sysco Ireland - Dairy delivery",        "-423.10", "MCF-2603-006", "Cost of Goods Sold"),
        ("2026-03-10", "Till Takings - Cafe",                   "1520.90", "MCF-2603-007", "Sales Revenue"),
        ("2026-03-12", "Wages - Kitchen staff",                "-3200.00", "MCF-2603-008", "Wages & Salaries"),
        ("2026-03-13", "Barry's Tea Wholesale",                 "-234.50", "MCF-2603-009", "Cost of Goods Sold"),
        ("2026-03-16", "Till Takings - Cafe",                   "1105.75", "MCF-2603-010", "Sales Revenue"),
    ]

    bank: list[BankRow] = []
    ledger: list[LedgerRow] = []
    for date, desc, amt, ref in bank_txns:
        bank.append(BankRow(date, desc, amt, "0.00", ref))
    for date, desc, amt, ref, cat in ledger_txns:
        ledger.append(LedgerRow(date, desc, amt, ref, cat))

    bank = _running_balance(bank, 7500.00)
    return bank, ledger


# ---------------------------------------------------------------------------
# T10 — Clean run after failure (identical to T01)
# ---------------------------------------------------------------------------

def _t10_data() -> tuple[list[BankRow], list[LedgerRow]]:
    return _t01_data()


# ---------------------------------------------------------------------------
# Master generation routine
# ---------------------------------------------------------------------------

SCENARIOS: dict[str, callable] = {
    "t01": _t01_data,
    "t02": _t02_data,
    "t03": _t03_data,
    "t04": _t04_data,
    "t05": _t05_data,
    "t06": _t06_data,
    "t07": _t07_data,
    "t08": _t08_data,
    "t09": _t09_data,
    "t10": _t10_data,
}


def generate_all(output_dir: Path | str) -> None:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for tag, fn in SCENARIOS.items():
        bank_rows, ledger_rows = fn()
        bank_path = output_dir / f"{tag}_bank.csv"
        ledger_path = output_dir / f"{tag}_ledger.csv"

        _write_csv(bank_path, BANK_HEADER, bank_rows)
        _write_csv(ledger_path, LEDGER_HEADER, ledger_rows)
        print(f"  {tag}: bank={len(bank_rows)} rows, ledger={len(ledger_rows)} rows  ->  {bank_path.name}, {ledger_path.name}")

    print(f"\nAll test data written to {output_dir.resolve()}")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) > 1:
        dest = Path(sys.argv[1])
    else:
        dest = Path(__file__).parent / "test_data"
    print("Generating Brennan & Sons Hardware Ltd — March 2026 test data\n")
    generate_all(dest)

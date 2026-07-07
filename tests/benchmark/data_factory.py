"""
Deterministic synthetic data factory for bank reconciliation benchmarks.

All generators accept a ``seed`` argument so that every run with the same
seed + size produces exactly the same CSV content.  The mix is designed to
exercise all matching passes in a realistic ratio without triggering the
suspicious-transaction heuristics (amounts kept ≤ 4 999 EUR, non-integer).

Dataset composition (n = total bank rows):
    80%  exact matches       — same date, same amount, same reference
     5%  rounding diffs      — same date, same reference, amount ± 0.01
     5%  fuzzy date pairs    — same amount/description, date ± 2 days
     5%  unmatched bank      — no ledger counterpart
     2.5% grouped 1:N        — 1 bank → 3 ledger (consolidated settlement)
     2.5% grouped N:1        — 3 bank → 1 ledger (partial payments)

Ledger count ≈ n × 0.975 (slightly fewer than bank because N:1 groups reduce
ledger entries).  The dataset does NOT intentionally trigger the anomaly gate
(>50% unmatched) because that would abort the run before measuring throughput.

CSV columns
-----------
Bank   : date, description, amount, balance, reference
Ledger : date, description, amount, reference, category
"""

from __future__ import annotations

import csv
import io
import random
from datetime import date, timedelta
from typing import List, NamedTuple, Tuple

# Fixed default seed — override for variant runs
DEFAULT_SEED: int = 20260310

# Benchmark base date: March 2026
_BASE_DATE: date = date(2026, 3, 1)
_DATE_SPREAD: int = 28          # spread transactions across 28 days

BANK_HEADER:   List[str] = ["date", "description", "amount", "balance", "reference"]
LEDGER_HEADER: List[str] = ["date", "description", "amount", "reference", "category"]

# ---------------------------------------------------------------------------
# Realistic description pool
# ---------------------------------------------------------------------------

_SUPPLIERS = [
    "Chadwicks Group", "Grafton Merchanting", "Dulux Paints Ireland",
    "Electric Ireland", "Bord Gais Energy", "Vodafone Ireland",
    "AIB Merchant Services", "Revenue Commissioners", "Irish Water",
    "An Post", "O'Brien Plant Hire", "Hevac Ltd", "Wavin Ireland",
    "Kilsaran Concrete", "Hennessy Timber", "Topline Trade Counter",
    "CRH Materials", "Heiton Buckley", "Readymix Ireland", "Brooks Group",
]
_CATEGORIES = [
    "Cost of Goods Sold", "Wages & Salaries", "Utilities",
    "Telecommunications", "Equipment Rental", "Office Expenses",
    "Bank Charges", "Tax", "Sales Revenue",
]
_ACTIONS = [
    "- Delivery", "- Monthly invoice", "- Trade counter", "- Stock order",
    "- Quarterly bill", "- Annual contract", "- Ad hoc purchase",
]


def _description(rng: random.Random) -> str:
    return rng.choice(_SUPPLIERS) + rng.choice(_ACTIONS)


def _category(rng: random.Random) -> str:
    return rng.choice(_CATEGORIES)


def _amount(rng: random.Random, lo: float = 50.0, hi: float = 2000.0) -> float:
    """Return a non-round, non-suspicious amount."""
    raw = rng.uniform(lo, hi)
    # Ensure it is not an integer multiple of 100 (avoids suspicious flag)
    cents = round(raw - int(raw), 2)
    if cents in (0.0, 0.50):
        cents = 0.37
    return round(int(raw) + cents, 2)


def _date(rng: random.Random) -> date:
    return _BASE_DATE + timedelta(days=rng.randint(0, _DATE_SPREAD - 1))


def _ref(seq: int) -> str:
    return f"BM-{seq:07d}"


# ---------------------------------------------------------------------------
# Row types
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


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------

def generate_dataset(
    n_bank_rows: int,
    seed: int = DEFAULT_SEED,
) -> Tuple[List[BankRow], List[LedgerRow]]:
    """
    Generate a synthetic bank / ledger dataset of approximately *n_bank_rows*
    bank transactions and a matching ledger.

    Parameters
    ----------
    n_bank_rows:
        Target number of bank-side transactions.  Actual count may differ
        by a small amount due to integer rounding of the mix percentages.
    seed:
        RNG seed; identical seed + n always produces identical output.

    Returns
    -------
    tuple[list[BankRow], list[LedgerRow]]
        Both lists are in the order they were generated (not sorted by date).
        Callers can sort by date if the ingestion layer requires it.
    """
    rng = random.Random(seed)

    n = n_bank_rows
    n_exact    = max(1, int(n * 0.80))
    n_rounding = max(1, int(n * 0.05))
    n_fuzzy    = max(1, int(n * 0.05))
    n_unmatched= max(1, int(n * 0.05))
    # Grouped: 1:N groups consume 1 bank row each
    n_1n       = max(1, int(n * 0.025))
    # Grouped N:1 groups consume 3 bank rows each
    n_n1_groups= max(1, int(n * 0.025 / 3))

    bank_rows:   List[BankRow]   = []
    ledger_rows: List[LedgerRow] = []

    seq = 1  # monotone reference counter

    # ------------------------------------------------------------------ #
    # 1. Exact 1:1 pairs
    # ------------------------------------------------------------------ #
    for _ in range(n_exact):
        d      = _date(rng)
        desc   = _description(rng)
        amt    = _amount(rng)
        ref    = _ref(seq); seq += 1
        cat    = _category(rng)

        bank_rows.append(BankRow(
            date=d.isoformat(), description=desc,
            amount=f"{amt:.2f}", balance="0.00", reference=ref,
        ))
        ledger_rows.append(LedgerRow(
            date=d.isoformat(), description=desc,
            amount=f"{amt:.2f}", reference=ref, category=cat,
        ))

    # ------------------------------------------------------------------ #
    # 2. Rounding differences (bank ± 0.01 vs ledger)
    # ------------------------------------------------------------------ #
    for _ in range(n_rounding):
        d      = _date(rng)
        desc   = _description(rng)
        bank_amt = _amount(rng)
        # Ledger is 0.01 less (within rounding_tolerance=0.02)
        ledger_amt = round(bank_amt - 0.01, 2)
        ref    = _ref(seq); seq += 1
        cat    = _category(rng)

        bank_rows.append(BankRow(
            date=d.isoformat(), description=desc,
            amount=f"{bank_amt:.2f}", balance="0.00", reference=ref,
        ))
        ledger_rows.append(LedgerRow(
            date=d.isoformat(), description=desc,
            amount=f"{ledger_amt:.2f}", reference=ref, category=cat,
        ))

    # ------------------------------------------------------------------ #
    # 3. Fuzzy date pairs (same amount + description, date shifted ±2 days,
    #    no reference so the exact-ref path is skipped)
    # ------------------------------------------------------------------ #
    for _ in range(n_fuzzy):
        d_bank = _date(rng)
        # Offset 1 or 2 days (within fuzzy_match_date_tolerance_days=3)
        offset = rng.randint(1, 2)
        d_ledger = d_bank + timedelta(days=offset)
        if d_ledger > _BASE_DATE + timedelta(days=_DATE_SPREAD + 5):
            d_ledger = d_bank - timedelta(days=offset)

        desc = _description(rng)
        amt  = _amount(rng)
        cat  = _category(rng)

        bank_rows.append(BankRow(
            date=d_bank.isoformat(), description=desc,
            amount=f"{amt:.2f}", balance="0.00", reference="",
        ))
        ledger_rows.append(LedgerRow(
            date=d_ledger.isoformat(), description=desc,
            amount=f"{amt:.2f}", reference="", category=cat,
        ))

    # ------------------------------------------------------------------ #
    # 4. Unmatched bank entries (no ledger counterpart)
    # ------------------------------------------------------------------ #
    for _ in range(n_unmatched):
        d    = _date(rng)
        desc = _description(rng)
        amt  = _amount(rng)

        bank_rows.append(BankRow(
            date=d.isoformat(), description=desc,
            amount=f"{amt:.2f}", balance="0.00", reference="",
        ))
        # No ledger entry

    # ------------------------------------------------------------------ #
    # 5. Grouped 1:N  (1 bank → 3 ledger, consolidated settlement)
    # ------------------------------------------------------------------ #
    for _ in range(n_1n):
        d_bank = _date(rng)
        # Three ledger amounts that together sum to bank_amount
        l1 = _amount(rng, 50, 500)
        l2 = _amount(rng, 50, 500)
        l3 = _amount(rng, 50, 500)
        bank_amt = round(l1 + l2 + l3, 2)
        cat = _category(rng)
        desc_bank = _description(rng)

        bank_rows.append(BankRow(
            date=d_bank.isoformat(), description=desc_bank,
            amount=f"{bank_amt:.2f}", balance="0.00", reference="",
        ))
        # Ledger entries on days 0, 1, 2 from bank date
        for i, l_amt in enumerate([l1, l2, l3]):
            d_l = d_bank + timedelta(days=i)
            ledger_rows.append(LedgerRow(
                date=d_l.isoformat(), description=_description(rng),
                amount=f"{l_amt:.2f}", reference="", category=cat,
            ))

    # ------------------------------------------------------------------ #
    # 6. Grouped N:1  (3 bank → 1 ledger, partial payments)
    # ------------------------------------------------------------------ #
    for _ in range(n_n1_groups):
        d_ledger = _date(rng)
        b1 = _amount(rng, 50, 500)
        b2 = _amount(rng, 50, 500)
        b3 = _amount(rng, 50, 500)
        ledger_amt = round(b1 + b2 + b3, 2)
        cat = _category(rng)

        ledger_rows.append(LedgerRow(
            date=d_ledger.isoformat(), description=_description(rng),
            amount=f"{ledger_amt:.2f}", reference="", category=cat,
        ))
        for i, b_amt in enumerate([b1, b2, b3]):
            d_b = d_ledger + timedelta(days=i)
            bank_rows.append(BankRow(
                date=d_b.isoformat(), description=_description(rng),
                amount=f"{b_amt:.2f}", balance="0.00", reference="",
            ))

    # Sort both by date (ingestion layer prefers ordered input)
    bank_rows.sort(key=lambda r: r.date)
    ledger_rows.sort(key=lambda r: r.date)

    return bank_rows, ledger_rows


# ---------------------------------------------------------------------------
# CSV serialisation helpers
# ---------------------------------------------------------------------------

def rows_to_csv_bytes(header: List[str], rows: List[tuple]) -> bytes:
    """Serialise rows to UTF-8 CSV bytes (for writing to temp files)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for row in rows:
        w.writerow(row)
    return buf.getvalue().encode("utf-8")


def write_csv(path: str, header: List[str], rows: List[tuple]) -> None:
    """Write rows to a CSV file on disk."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for row in rows:
            w.writerow(row)


# ---------------------------------------------------------------------------
# Dataset statistics (for display)
# ---------------------------------------------------------------------------

def dataset_stats(bank_rows: List[BankRow], ledger_rows: List[LedgerRow]) -> dict:
    """Return a summary of the generated dataset."""
    return {
        "bank_rows": len(bank_rows),
        "ledger_rows": len(ledger_rows),
        "bank_with_reference": sum(1 for r in bank_rows if r.reference),
        "bank_without_reference": sum(1 for r in bank_rows if not r.reference),
    }

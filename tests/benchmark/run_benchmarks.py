"""
Benchmark runner for the Zinc Systems bank reconciliation engine.

Measures performance at 1 000, 10 000, and 100 000 rows.

Usage
-----
    python tests/benchmark/run_benchmarks.py               # runs 1k and 10k
    python tests/benchmark/run_benchmarks.py --sizes 1k    # specific size
    python tests/benchmark/run_benchmarks.py --sizes 1k 10k 100k   # all sizes
    python tests/benchmark/run_benchmarks.py --seed 42     # custom seed
    python tests/benchmark/run_benchmarks.py --no-memory   # skip memory tracking

Output
------
Prints a table to stdout.
Writes a JSON result file to reports/ (never overwrites; uses timestamp suffix).

Notes on 100k rows
------------------
The current L3 matching engine is O(n × m) per pass.  With 100k bank and
≈100k ledger transactions, Pass 1 alone performs roughly
  80 000 × 80 000 / date_spread ≈ 229M comparisons in Python.
Expect runtime of several minutes on a typical development machine.
If a --timeout is set, the 100k run will be reported as TIMED OUT.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import tracemalloc
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Ensure the repo root is on the path so app.* imports work
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from tests.benchmark.data_factory import (
    BANK_HEADER,
    LEDGER_HEADER,
    dataset_stats,
    generate_dataset,
    write_csv,
)
from app.services.reconciliation_engine import ReconciliationEngine
from app.schemas.transaction import GroupedMatchTier


# ---------------------------------------------------------------------------
# Result schema
# ---------------------------------------------------------------------------

@dataclass
class BenchmarkResult:
    label: str                          # e.g. "1k", "10k", "100k"
    n_bank_rows: int                    # target bank row count
    actual_bank_rows: int               # actual generated count
    actual_ledger_rows: int             # actual generated count
    seed: int

    # Timing
    data_gen_seconds: float             # time to generate synthetic data
    reconciliation_seconds: float       # time for engine.run_reconciliation()
    total_seconds: float                # data_gen + reconciliation

    # Throughput
    bank_rows_per_second: float         # based on reconciliation time only
    total_rows_per_second: float        # bank + ledger rows per reconciliation second

    # Outcomes
    status: str                         # "COMPLETED" | "FAILED" | "TIMED_OUT"
    matched_exact: int
    fuzzy_matched: int
    grouped_matches: int
    escalations: int
    auto_fixes: int
    error: Optional[str] = None

    # Memory (optional)
    peak_memory_mb: Optional[float] = None

    def to_row(self) -> List[str]:
        """Return a compact display row."""
        mem = f"{self.peak_memory_mb:.1f} MB" if self.peak_memory_mb else "n/a"
        return [
            self.label,
            str(self.actual_bank_rows),
            str(self.actual_ledger_rows),
            f"{self.reconciliation_seconds:.3f}s",
            f"{self.bank_rows_per_second:,.0f}",
            self.status,
            str(self.matched_exact),
            str(self.fuzzy_matched),
            str(self.grouped_matches),
            str(self.escalations),
            str(self.auto_fixes),
            mem,
            self.error or "",
        ]


# ---------------------------------------------------------------------------
# Single benchmark run
# ---------------------------------------------------------------------------

_SIZE_MAP: Dict[str, int] = {
    "1k":   1_000,
    "10k":  10_000,
    "100k": 100_000,
}


def _count_grouped(engine: ReconciliationEngine) -> int:
    """Count grouped match results from the last engine run."""
    return len(getattr(engine, "_last_grouped_results", []))


def run_one(
    label: str,
    n_rows: int,
    seed: int,
    track_memory: bool,
    timeout: Optional[float],
) -> BenchmarkResult:
    """
    Run the reconciliation engine on a synthetic dataset of *n_rows* bank
    transactions and return a BenchmarkResult.

    Parameters
    ----------
    label:
        Human-readable size label (e.g. "1k").
    n_rows:
        Target number of bank rows.
    seed:
        RNG seed for deterministic data generation.
    track_memory:
        If True, use tracemalloc to capture peak memory usage.
    timeout:
        If not None, abort the run if reconciliation exceeds this many seconds
        and return a TIMED_OUT result.
    """
    # ---- 1. Generate data -----------------------------------------------
    gen_start = time.perf_counter()
    bank_rows, ledger_rows = generate_dataset(n_rows, seed=seed)
    gen_elapsed = time.perf_counter() - gen_start

    stats = dataset_stats(bank_rows, ledger_rows)

    # ---- 2. Write to temp files -----------------------------------------
    with tempfile.TemporaryDirectory(prefix="zinc_bench_") as tmp:
        bank_path   = os.path.join(tmp, "bank.csv")
        ledger_path = os.path.join(tmp, "ledger.csv")
        out_dir     = os.path.join(tmp, "out")
        os.makedirs(out_dir, exist_ok=True)

        write_csv(bank_path,   BANK_HEADER,   bank_rows)
        write_csv(ledger_path, LEDGER_HEADER, ledger_rows)

        # ---- 3. Run engine ------------------------------------------
        engine = ReconciliationEngine()

        if track_memory:
            tracemalloc.start()

        recon_start = time.perf_counter()

        try:
            if timeout is not None:
                # Run in a thread with a timeout check
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    future = ex.submit(
                        engine.run_reconciliation,
                        bank_path, ledger_path, out_dir
                    )
                    try:
                        result = future.result(timeout=timeout)
                    except concurrent.futures.TimeoutError:
                        peak_mb = None
                        if track_memory:
                            _, peak = tracemalloc.get_traced_memory()
                            peak_mb = peak / 1_048_576
                            tracemalloc.stop()
                        elapsed_recon = time.perf_counter() - recon_start
                        return BenchmarkResult(
                            label=label,
                            n_bank_rows=n_rows,
                            actual_bank_rows=stats["bank_rows"],
                            actual_ledger_rows=stats["ledger_rows"],
                            seed=seed,
                            data_gen_seconds=round(gen_elapsed, 4),
                            reconciliation_seconds=round(elapsed_recon, 4),
                            total_seconds=round(gen_elapsed + elapsed_recon, 4),
                            bank_rows_per_second=0.0,
                            total_rows_per_second=0.0,
                            status="TIMED_OUT",
                            matched_exact=0,
                            fuzzy_matched=0,
                            grouped_matches=0,
                            escalations=0,
                            auto_fixes=0,
                            error=f"Exceeded timeout of {timeout:.0f}s",
                            peak_memory_mb=peak_mb,
                        )
            else:
                result = engine.run_reconciliation(bank_path, ledger_path, out_dir)

        except Exception as exc:
            elapsed_recon = time.perf_counter() - recon_start
            peak_mb = None
            if track_memory:
                _, peak = tracemalloc.get_traced_memory()
                peak_mb = peak / 1_048_576
                tracemalloc.stop()
            return BenchmarkResult(
                label=label,
                n_bank_rows=n_rows,
                actual_bank_rows=stats["bank_rows"],
                actual_ledger_rows=stats["ledger_rows"],
                seed=seed,
                data_gen_seconds=round(gen_elapsed, 4),
                reconciliation_seconds=round(elapsed_recon, 4),
                total_seconds=round(gen_elapsed + elapsed_recon, 4),
                bank_rows_per_second=0.0,
                total_rows_per_second=0.0,
                status="FAILED",
                matched_exact=0,
                fuzzy_matched=0,
                grouped_matches=0,
                escalations=0,
                auto_fixes=0,
                error=str(exc),
                peak_memory_mb=peak_mb,
            )

        elapsed_recon = time.perf_counter() - recon_start

        peak_mb: Optional[float] = None
        if track_memory:
            _, peak = tracemalloc.get_traced_memory()
            peak_mb = round(peak / 1_048_576, 2)
            tracemalloc.stop()

    # ---- 4. Compute metrics ---------------------------------------------
    actual_bank   = stats["bank_rows"]
    actual_ledger = stats["ledger_rows"]
    total_rows    = actual_bank + actual_ledger

    rows_per_sec_bank  = actual_bank  / elapsed_recon if elapsed_recon > 0 else 0.0
    rows_per_sec_total = total_rows   / elapsed_recon if elapsed_recon > 0 else 0.0

    grouped_count = _count_grouped(engine)
    run = result.run

    return BenchmarkResult(
        label=label,
        n_bank_rows=n_rows,
        actual_bank_rows=actual_bank,
        actual_ledger_rows=actual_ledger,
        seed=seed,
        data_gen_seconds=round(gen_elapsed, 4),
        reconciliation_seconds=round(elapsed_recon, 4),
        total_seconds=round(gen_elapsed + elapsed_recon, 4),
        bank_rows_per_second=round(rows_per_sec_bank, 1),
        total_rows_per_second=round(rows_per_sec_total, 1),
        status=run.status if run else "UNKNOWN",
        matched_exact=run.matched if run else 0,
        fuzzy_matched=run.fuzzy_matched if run else 0,
        grouped_matches=grouped_count,
        escalations=result.escalation_count if result else 0,
        auto_fixes=result.auto_fix_count if result else 0,
        error=result.error if result else None,
        peak_memory_mb=peak_mb,
    )


# ---------------------------------------------------------------------------
# Multi-run driver
# ---------------------------------------------------------------------------

def run_all(
    sizes: List[str],
    seed: int,
    track_memory: bool,
    timeout: Optional[float],
) -> List[BenchmarkResult]:
    results: List[BenchmarkResult] = []
    for label in sizes:
        if label not in _SIZE_MAP:
            print(f"[WARN] Unknown size label '{label}'. Valid: {list(_SIZE_MAP)}")
            continue

        n = _SIZE_MAP[label]
        print(f"\n{'='*60}")
        print(f"  Running benchmark: {label} ({n:,} target bank rows, seed={seed})")
        print(f"{'='*60}")
        r = run_one(label, n, seed, track_memory, timeout)
        results.append(r)

        print(f"  Data generation : {r.data_gen_seconds:.3f}s")
        print(f"  Reconciliation  : {r.reconciliation_seconds:.3f}s")
        print(f"  Status          : {r.status}")
        if r.error:
            print(f"  Error/Timeout   : {r.error}")
        print(f"  Bank rows       : {r.actual_bank_rows:,}")
        print(f"  Ledger rows     : {r.actual_ledger_rows:,}")
        print(f"  Throughput      : {r.bank_rows_per_second:,.0f} bank rows/sec")
        print(f"  Exact matched   : {r.matched_exact:,}")
        print(f"  Fuzzy matched   : {r.fuzzy_matched:,}")
        print(f"  Grouped matches : {r.grouped_matches:,}")
        print(f"  Escalations     : {r.escalations:,}")
        print(f"  Auto-fixes      : {r.auto_fixes:,}")
        if r.peak_memory_mb is not None:
            print(f"  Peak memory     : {r.peak_memory_mb:.1f} MB")

    return results


# ---------------------------------------------------------------------------
# Output persistence
# ---------------------------------------------------------------------------

def _reports_dir() -> Path:
    return Path(_REPO_ROOT) / "reports"


def save_results(results: List[BenchmarkResult], seed: int) -> str:
    """Write results to a timestamped JSON file in reports/."""
    out_dir = _reports_dir()
    out_dir.mkdir(exist_ok=True)

    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    filename = f"benchmark_{ts}.json"
    path = out_dir / filename

    payload = {
        "timestamp_utc": datetime.utcnow().isoformat(),
        "seed": seed,
        "sizes_run": [r.label for r in results],
        "results": [asdict(r) for r in results],
        "notes": (
            "Reconciliation time only (excludes data generation). "
            "Engine is O(n×m/date_spread) for exact pass; "
            "100k rows may time out on development hardware."
        ),
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    return str(path)


def print_summary_table(results: List[BenchmarkResult]) -> None:
    """Print a compact results table."""
    cols = [
        "Size", "Bank", "Ledger", "Recon time",
        "Bank rows/s", "Status", "Exact", "Fuzzy",
        "Grouped", "Escalations", "Auto-fixes", "Peak mem", "Error",
    ]
    header_fmt = "{:<6} {:>8} {:>8} {:>12} {:>12} {:>12} {:>7} {:>6} {:>8} {:>12} {:>11} {:>10} {}"
    row_fmt    = "{:<6} {:>8} {:>8} {:>12} {:>12} {:>12} {:>7} {:>6} {:>8} {:>12} {:>11} {:>10} {}"

    print("\n")
    print("=" * 110)
    print("  BENCHMARK SUMMARY")
    print("=" * 110)
    print(header_fmt.format(*cols))
    print("-" * 110)
    for r in results:
        print(row_fmt.format(*r.to_row()))
    print("=" * 110)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Bank reconciliation benchmark runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument(
        "--sizes",
        nargs="+",
        default=["1k", "10k"],
        choices=list(_SIZE_MAP.keys()),
        metavar="SIZE",
        help="Dataset sizes to benchmark (default: 1k 10k).",
    )
    p.add_argument(
        "--seed",
        type=int,
        default=20260310,
        help="RNG seed for deterministic data (default: 20260310).",
    )
    p.add_argument(
        "--no-memory",
        action="store_true",
        help="Skip tracemalloc memory tracking.",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Abort a size if reconciliation exceeds this many seconds.",
    )
    p.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write a JSON report to reports/.",
    )
    return p.parse_args()


def main() -> None:
    args = _parse_args()

    print("Zinc Systems — Bank Reconciliation Benchmark")
    print(f"Sizes     : {args.sizes}")
    print(f"Seed      : {args.seed}")
    print(f"Memory    : {'off' if args.no_memory else 'on (tracemalloc)'}")
    print(f"Timeout   : {f'{args.timeout:.0f}s' if args.timeout else 'none'}")

    results = run_all(
        sizes=args.sizes,
        seed=args.seed,
        track_memory=not args.no_memory,
        timeout=args.timeout,
    )

    print_summary_table(results)

    if not args.no_save and results:
        path = save_results(results, args.seed)
        print(f"\nResults saved to: {path}")
    else:
        print("\n(Results not saved — pass without --no-save to persist)")


if __name__ == "__main__":
    main()

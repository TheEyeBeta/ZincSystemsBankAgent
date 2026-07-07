"""
Layer 2 - Normalisation Layer

Converts raw bank and ledger DataFrames into standardised Transaction objects.
Handles date format normalisation, amount sign conventions, and duplicate detection.
"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional

import pandas as pd

from app.schemas.transaction import Transaction, TransactionSource, TransactionStatus


class NormalisationError(Exception):
    """Raised when transaction normalisation fails."""
    pass


# Date patterns ordered from most specific to least ambiguous
_DATE_PATTERNS: list[tuple[str, str]] = [
    # ISO 8601: YYYY-MM-DD or YYYY/MM/DD
    (r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}$", "%Y{sep}%m{sep}%d"),
    # DD/MM/YYYY or DD-MM-YYYY
    (r"^\d{1,2}/\d{1,2}/\d{4}$", "%d/%m/%Y"),
    (r"^\d{1,2}-\d{1,2}-\d{4}$", "%d-%m-%Y"),
    # MM/DD/YYYY (fallback; tried after DD/MM/YYYY)
    (r"^\d{1,2}/\d{1,2}/\d{4}$", "%m/%d/%Y"),
    (r"^\d{1,2}-\d{1,2}-\d{4}$", "%m-%d-%Y"),
]


class NormalisationLayer:
    """Converts raw DataFrames into normalised Transaction objects."""

    def normalise_bank_transactions(self, df: pd.DataFrame) -> list[Transaction]:
        """
        Convert a bank statement DataFrame into a list of Transaction objects.

        Each row becomes a Transaction with source=BANK and status=UNMATCHED.

        Args:
            df: A validated bank statement DataFrame with at least
                date, description, amount, and balance columns.

        Returns:
            A list of Transaction objects.

        Raises:
            NormalisationError: If any row cannot be normalised.
        """
        transactions: list[Transaction] = []
        for idx, row in df.iterrows():
            try:
                txn = self._row_to_transaction(
                    row=row,
                    row_index=int(idx),
                    source=TransactionSource.BANK,
                )
                transactions.append(txn)
            except NormalisationError:
                raise
            except Exception as exc:
                raise NormalisationError(
                    f"Failed to normalise bank transaction at row {idx}: {exc}"
                )
        return transactions

    def normalise_ledger_transactions(self, df: pd.DataFrame) -> list[Transaction]:
        """
        Convert a ledger DataFrame into a list of Transaction objects.

        Each row becomes a Transaction with source=LEDGER and status=UNMATCHED.
        After conversion, duplicate entries are detected and flagged.

        Args:
            df: A validated ledger DataFrame with at least
                date, description, and amount columns.

        Returns:
            A list of Transaction objects.

        Raises:
            NormalisationError: If any row cannot be normalised.
        """
        transactions: list[Transaction] = []
        for idx, row in df.iterrows():
            try:
                txn = self._row_to_transaction(
                    row=row,
                    row_index=int(idx),
                    source=TransactionSource.LEDGER,
                )
                transactions.append(txn)
            except NormalisationError:
                raise
            except Exception as exc:
                raise NormalisationError(
                    f"Failed to normalise ledger transaction at row {idx}: {exc}"
                )

        # Flag duplicates within ledger data
        duplicate_pairs = self.detect_duplicates(transactions)
        if duplicate_pairs:
            flagged_ids: set[str] = set()
            for txn_a, txn_b in duplicate_pairs:
                flagged_ids.add(txn_a.transaction_id)
                flagged_ids.add(txn_b.transaction_id)
            for txn in transactions:
                if txn.transaction_id in flagged_ids:
                    txn.status = TransactionStatus.DISCREPANCY

        return transactions

    def _parse_date(self, date_str: str) -> date:
        """
        Parse a date string in various common formats into an ISO date.

        Supported formats:
            - YYYY-MM-DD / YYYY/MM/DD  (ISO 8601)
            - DD/MM/YYYY / DD-MM-YYYY
            - MM/DD/YYYY / MM-DD-YYYY  (fallback when DD/MM fails)

        Args:
            date_str: The raw date string.

        Returns:
            A Python date object.

        Raises:
            NormalisationError: If the date string cannot be parsed.
        """
        cleaned = date_str.strip()
        if not cleaned:
            raise NormalisationError("Date value is empty.")

        # Strip time component if present (e.g. "2026-03-18 22:41")
        if " " in cleaned:
            cleaned = cleaned.split(" ")[0]

        # Try ISO format first (unambiguous)
        iso_match = re.match(r"^(\d{4})([-/])(\d{1,2})\2(\d{1,2})$", cleaned)
        if iso_match:
            year, _, month, day = (
                int(iso_match.group(1)),
                iso_match.group(2),
                int(iso_match.group(3)),
                int(iso_match.group(4)),
            )
            return self._build_date(year, month, day, cleaned)

        # Try DD/MM/YYYY or DD-MM-YYYY, falling back to MM/DD/YYYY
        slash_dash = re.match(r"^(\d{1,2})([-/])(\d{1,2})\2(\d{4})$", cleaned)
        if slash_dash:
            part1 = int(slash_dash.group(1))
            part2 = int(slash_dash.group(3))
            year = int(slash_dash.group(4))

            # Attempt DD/MM/YYYY first
            if 1 <= part1 <= 31 and 1 <= part2 <= 12:
                try:
                    return self._build_date(year, part2, part1, cleaned)
                except NormalisationError:
                    pass

            # Fall back to MM/DD/YYYY
            if 1 <= part1 <= 12 and 1 <= part2 <= 31:
                return self._build_date(year, part1, part2, cleaned)

        raise NormalisationError(
            f"Unable to parse date '{cleaned}'. "
            "Expected formats: YYYY-MM-DD, DD/MM/YYYY, or MM/DD/YYYY."
        )

    # -------------------------------------------------------------------------
    # Duplicate detection
    # -------------------------------------------------------------------------

    def detect_duplicates(
        self, transactions: list[Transaction]
    ) -> list[tuple[Transaction, Transaction]]:
        """
        Identify duplicate entries within a list of transactions.

        Two transactions are considered duplicates when they share the same
        date, description (case-insensitive), and amount.

        Args:
            transactions: The list of Transaction objects to examine.

        Returns:
            A list of (transaction_a, transaction_b) tuples for each
            duplicate pair found.
        """
        duplicates: list[tuple[Transaction, Transaction]] = []
        seen: dict[tuple[date, str, Decimal], list[Transaction]] = {}

        for txn in transactions:
            key = (txn.date, txn.description.strip().lower(), txn.amount)
            if key in seen:
                # Pair with every previously-seen transaction sharing this key
                for prev_txn in seen[key]:
                    duplicates.append((prev_txn, txn))
                seen[key].append(txn)
            else:
                seen[key] = [txn]

        return duplicates

    # -------------------------------------------------------------------------
    # Internal helpers
    # -------------------------------------------------------------------------

    def _row_to_transaction(
        self,
        row: pd.Series,
        row_index: int,
        source: TransactionSource,
    ) -> Transaction:
        """
        Convert a single DataFrame row into a Transaction object.

        Args:
            row: A pandas Series representing one row.
            row_index: The zero-based row index (for error messages).
            source: The TransactionSource (BANK or LEDGER).

        Returns:
            A Transaction object.

        Raises:
            NormalisationError: If required fields are missing or invalid.
        """
        # Extract and validate date
        raw_date = str(row.get("date", "")).strip()
        if not raw_date:
            raise NormalisationError(
                f"Missing date value at row {row_index}."
            )
        parsed_date = self._parse_date(raw_date)

        # Extract and validate description
        description = str(row.get("description", "")).strip()
        if not description:
            raise NormalisationError(
                f"Missing description value at row {row_index}."
            )

        # Extract and validate amount
        raw_amount = str(row.get("amount", "")).strip()
        if not raw_amount:
            raise NormalisationError(
                f"Missing amount value at row {row_index}."
            )
        amount = self._parse_amount(raw_amount, row_index)

        # Extract optional reference
        reference = self._extract_reference(row)

        return Transaction(
            date=parsed_date,
            description=description,
            amount=amount,
            source=source,
            status=TransactionStatus.UNMATCHED,
            original_reference=reference,
        )

    @staticmethod
    def _parse_amount(raw: str, row_index: int) -> Decimal:
        """
        Parse a raw amount string into a Decimal.

        Using Decimal (rather than float) at parse time preserves the exact
        decimal value from the source file and avoids IEEE-754 rounding.

        Handles common formatting: currency symbols, thousands separators,
        parenthesised negatives (accounting notation), and CR/DR suffixes.

        Args:
            raw: The raw amount string.
            row_index: The row index for error reporting.

        Returns:
            A Decimal where debits are negative and credits are positive.

        Raises:
            NormalisationError: If the amount cannot be parsed.
        """
        cleaned = raw.strip()

        # Detect accounting-style negatives: (1,234.56)
        is_negative = False
        if cleaned.startswith("(") and cleaned.endswith(")"):
            is_negative = True
            cleaned = cleaned[1:-1].strip()

        # Handle CR/DR suffixes
        upper = cleaned.upper()
        if upper.endswith("DR"):
            is_negative = True
            cleaned = cleaned[:-2].strip()
        elif upper.endswith("CR"):
            is_negative = False
            cleaned = cleaned[:-2].strip()

        # Strip currency symbols and whitespace
        cleaned = re.sub(r"[^\d.\-+,]", "", cleaned)

        # Remove thousands separators (commas)
        cleaned = cleaned.replace(",", "")

        if not cleaned:
            raise NormalisationError(
                f"Unable to parse amount '{raw}' at row {row_index}."
            )

        try:
            # Parse directly from the cleaned string — never via float — so
            # values like "1234.56" become Decimal('1234.56') exactly.
            value = Decimal(cleaned)
        except InvalidOperation:
            raise NormalisationError(
                f"Unable to parse amount '{raw}' at row {row_index}."
            )

        if is_negative:
            value = -abs(value)

        return value

    @staticmethod
    def _extract_reference(row: pd.Series) -> Optional[str]:
        """Extract the reference field if present and non-empty."""
        ref = str(row.get("reference", "")).strip()
        return ref if ref else None

    @staticmethod
    def _build_date(year: int, month: int, day: int, original: str) -> date:
        """
        Build a date object, raising NormalisationError on invalid values.

        Args:
            year: The year component.
            month: The month component.
            day: The day component.
            original: The original date string (for error messages).

        Returns:
            A Python date object.

        Raises:
            NormalisationError: If the date components are invalid.
        """
        try:
            return date(year, month, day)
        except ValueError:
            raise NormalisationError(
                f"Invalid date values in '{original}': "
                f"year={year}, month={month}, day={day}."
            )

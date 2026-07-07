"""
Layer 1 - Ingestion Layer

Accepts and validates bank statement and ledger input files.
Supported formats: CSV for bank statements (PDF/OFX stubbed), CSV/XLSX for ledgers.
Returns parsed pandas DataFrames after validation.
"""

import os
from typing import Set

import pandas as pd


class IngestionError(Exception):
    """Raised when file ingestion or validation fails."""
    pass


# Column definitions
BANK_REQUIRED_COLUMNS: Set[str] = {"date", "description", "amount", "balance"}
LEDGER_REQUIRED_COLUMNS: Set[str] = {"date", "description", "amount"}
SUPPORTED_BANK_FORMATS: Set[str] = {".csv", ".pdf", ".ofx"}
SUPPORTED_LEDGER_FORMATS: Set[str] = {".csv", ".xlsx"}


class IngestionLayer:
    """Ingests and validates bank statement and ledger files."""

    def ingest_bank_statement(self, file_path: str) -> pd.DataFrame:
        """
        Parse and validate a bank statement file.

        Args:
            file_path: Path to the bank statement file.

        Returns:
            A validated pandas DataFrame containing bank transactions.

        Raises:
            IngestionError: If the file cannot be read or fails validation.
        """
        ext = self._get_extension(file_path)
        if ext not in SUPPORTED_BANK_FORMATS:
            raise IngestionError(
                f"Unsupported bank statement format '{ext}'. "
                f"Supported formats: {', '.join(sorted(SUPPORTED_BANK_FORMATS))}"
            )

        if ext == ".pdf":
            raise IngestionError(
                "PDF bank statement parsing is not yet implemented. "
                "Please provide a CSV file."
            )

        if ext == ".ofx":
            raise IngestionError(
                "OFX bank statement parsing is not yet implemented. "
                "Please provide a CSV file."
            )

        df = self._read_csv(file_path, "bank statement")
        self._validate_not_empty(df, "bank statement")
        self._normalise_column_names(df)
        self._harmonise_bank_statement_columns(df)
        self._validate_columns(df, BANK_REQUIRED_COLUMNS, "bank statement")
        self._check_duplicate_references(df, "bank statement")
        return df

    def ingest_ledger(self, file_path: str) -> pd.DataFrame:
        """
        Parse and validate a ledger file.

        Args:
            file_path: Path to the ledger file.

        Returns:
            A validated pandas DataFrame containing ledger entries.

        Raises:
            IngestionError: If the file cannot be read or fails validation.
        """
        ext = self._get_extension(file_path)
        if ext not in SUPPORTED_LEDGER_FORMATS:
            raise IngestionError(
                f"Unsupported ledger format '{ext}'. "
                f"Supported formats: {', '.join(sorted(SUPPORTED_LEDGER_FORMATS))}"
            )

        if ext == ".csv":
            df = self._read_csv(file_path, "ledger")
        else:
            df = self._read_xlsx(file_path, "ledger")

        self._validate_not_empty(df, "ledger")
        self._normalise_column_names(df)
        self._validate_columns(df, LEDGER_REQUIRED_COLUMNS, "ledger")
        # Note: duplicate references in ledger are NOT rejected at L1.
        # They are real-world data quality issues detected by L2 and
        # handled by L4 (auto-fix or escalation). Only bank statements
        # are checked for duplicate references (indicates file corruption).
        return df

    # -------------------------------------------------------------------------
    # Validation helpers
    # -------------------------------------------------------------------------

    def _validate_not_empty(self, df: pd.DataFrame, file_type: str) -> None:
        """
        Verify that the DataFrame contains at least one row of data.

        Raises:
            IngestionError: If the DataFrame is empty.
        """
        if df.empty:
            raise IngestionError(
                f"The {file_type} file is empty or contains no data rows."
            )

    def _harmonise_bank_statement_columns(self, df: pd.DataFrame) -> None:
        """
        Map bank-export column aliases into the canonical schema used by later layers.

        Supported aliases:
            - transaction_date -> date
            - debit/credit -> amount

        The derived amount column uses negative values for debits and positive
        values for credits so L2 can continue to parse a single canonical field.
        """
        rename_map: dict[str, str] = {}
        if "date" not in df.columns and "transaction_date" in df.columns:
            rename_map["transaction_date"] = "date"

        if rename_map:
            df.rename(columns=rename_map, inplace=True)

        if "amount" not in df.columns and {"debit", "credit"}.intersection(df.columns):
            df["amount"] = df.apply(self._derive_amount_from_split_columns, axis=1)

    @staticmethod
    def _derive_amount_from_split_columns(row: pd.Series) -> str:
        """
        Build a canonical amount string from separate debit/credit columns.

        Debits are stored as negative values and credits as positive values.
        Empty rows are returned as an empty string so validation can fail
        naturally if neither side contains a usable amount.
        """
        debit = str(row.get("debit", "")).strip()
        credit = str(row.get("credit", "")).strip()

        if debit and credit:
            raise IngestionError(
                "Bank statement row contains both debit and credit values."
            )

        if debit:
            return IngestionLayer._normalise_amount_text(debit, negative=True)
        if credit:
            return IngestionLayer._normalise_amount_text(credit, negative=False)
        return ""

    @staticmethod
    def _normalise_amount_text(value: str, *, negative: bool) -> str:
        """Convert a raw numeric string into a canonical signed decimal string."""
        cleaned = value.replace(",", "").strip()
        amount = float(cleaned)
        if negative:
            amount = -abs(amount)
        else:
            amount = abs(amount)
        return f"{amount:.2f}"

    def _validate_columns(
        self,
        df: pd.DataFrame,
        required_columns: Set[str],
        file_type: str,
    ) -> None:
        """
        Verify that all required columns are present in the DataFrame.

        Raises:
            IngestionError: If one or more required columns are missing.
        """
        actual_columns = set(df.columns)
        missing = required_columns - actual_columns
        if missing:
            raise IngestionError(
                f"The {file_type} file is missing required column(s): "
                f"{', '.join(sorted(missing))}. "
                f"Found columns: {', '.join(sorted(actual_columns))}"
            )

    def _check_duplicate_references(self, df: pd.DataFrame, file_type: str) -> None:
        """
        Check for duplicate transaction references if a 'reference' column exists.

        Raises:
            IngestionError: If duplicate references are detected.
        """
        if "reference" not in df.columns:
            return

        # Exclude empty/null references from the duplicate check
        refs = df["reference"].dropna()
        refs = refs[refs.astype(str).str.strip() != ""]

        duplicates = refs[refs.duplicated(keep=False)]
        if not duplicates.empty:
            dup_values = sorted(duplicates.unique().astype(str))
            raise IngestionError(
                f"Duplicate transaction references detected in {file_type}: "
                f"{', '.join(dup_values)}"
            )

    # -------------------------------------------------------------------------
    # File reading helpers
    # -------------------------------------------------------------------------

    @staticmethod
    def _get_extension(file_path: str) -> str:
        """Return the lowercase file extension, raising if the file does not exist."""
        if not os.path.isfile(file_path):
            raise IngestionError(f"File not found: {file_path}")
        _, ext = os.path.splitext(file_path)
        return ext.lower()

    @staticmethod
    def _normalise_column_names(df: pd.DataFrame) -> None:
        """Lowercase and strip whitespace from all column names in-place."""
        df.columns = [col.strip().lower() for col in df.columns]

    @staticmethod
    def _read_csv(file_path: str, file_type: str) -> pd.DataFrame:
        """
        Read a CSV file into a DataFrame.

        Raises:
            IngestionError: If the file cannot be parsed.
        """
        try:
            df = pd.read_csv(file_path, dtype=str, keep_default_na=False)
            return df
        except pd.errors.EmptyDataError:
            raise IngestionError(
                f"The {file_type} CSV file is empty or contains no data."
            )
        except pd.errors.ParserError as exc:
            raise IngestionError(
                f"Failed to parse {file_type} CSV file: {exc}"
            )
        except Exception as exc:
            raise IngestionError(
                f"Unexpected error reading {file_type} CSV file: {exc}"
            )

    @staticmethod
    def _read_xlsx(file_path: str, file_type: str) -> pd.DataFrame:
        """
        Read an XLSX file into a DataFrame.

        Raises:
            IngestionError: If the file cannot be parsed.
        """
        try:
            df = pd.read_excel(file_path, dtype=str, keep_default_na=False)
            return df
        except Exception as exc:
            raise IngestionError(
                f"Failed to read {file_type} XLSX file: {exc}"
            )

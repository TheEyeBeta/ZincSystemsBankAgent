from decimal import Decimal

from pydantic import BaseModel, field_serializer
from enum import Enum
from datetime import date, datetime
from typing import List, Optional
import uuid


class TransactionSource(str, Enum):
    BANK = "BANK"
    LEDGER = "LEDGER"


class TransactionStatus(str, Enum):
    UNMATCHED = "UNMATCHED"
    MATCHED = "MATCHED"
    DISCREPANCY = "DISCREPANCY"
    ESCALATED = "ESCALATED"
    FUZZY_MATCH = "FUZZY_MATCH"


class MatchTier(str, Enum):
    EXACT = "TIER_1_EXACT"                        # amount equal, same date, ref/desc match
    TOLERANCE_MATCH = "TIER_1B_TOLERANCE_MATCH"   # within rounding tolerance but not equal
    FUZZY = "TIER_2_FUZZY"                        # date within tolerance, desc similarity
    NONE = "TIER_3_NO_MATCH"


class EscalationReason(str, Enum):
    UNMATCHED_BANK_TRANSACTION = "UNMATCHED_BANK_TRANSACTION"
    AMOUNT_DISCREPANCY = "AMOUNT_DISCREPANCY"
    SUSPICIOUS_TRANSACTION = "SUSPICIOUS_TRANSACTION"
    UNKNOWN_ISSUE_TYPE = "UNKNOWN_ISSUE_TYPE"
    INGESTION_FAILURE = "INGESTION_FAILURE"
    NORMALISATION_FAILURE = "NORMALISATION_FAILURE"
    ANOMALY_DETECTED = "ANOMALY_DETECTED"
    GROUPED_MATCH_REVIEW = "GROUPED_MATCH_REVIEW"
    # Negative-amount (refund/reversal) transaction with no matching ledger entry.
    # Distinct from UNMATCHED_BANK_TRANSACTION so reviewers immediately understand
    # the financial context (credit/refund) rather than inferring it from the sign.
    NEGATIVE_AMOUNT_REQUIRES_REVIEW = "NEGATIVE_AMOUNT_REQUIRES_REVIEW"


class AutoFixType(str, Enum):
    ROUNDING_CORRECTION = "ROUNDING_CORRECTION"
    DATE_FORMAT_CORRECTION = "DATE_FORMAT_CORRECTION"
    DUPLICATE_REMOVAL = "DUPLICATE_REMOVAL"


class Transaction(BaseModel):
    transaction_id: str = ""
    date: date
    description: str
    # Stored as Decimal for financial precision.  Pydantic v2 coerces
    # float inputs via str(value) → safe against IEEE-754 rounding.
    # Serialised as float in JSON responses for API compatibility.
    amount: Decimal
    source: TransactionSource
    status: TransactionStatus = TransactionStatus.UNMATCHED
    original_reference: Optional[str] = None

    @field_serializer("amount")
    def _serialize_amount(self, v: Decimal) -> float:
        """Emit amount as a JSON number (float) for API/log compatibility."""
        return float(v)

    def model_post_init(self, __context):
        if not self.transaction_id:
            self.transaction_id = str(uuid.uuid4())


class MatchResult(BaseModel):
    bank_transaction: Transaction
    ledger_transaction: Optional[Transaction] = None
    tier: MatchTier
    confidence: float = 0.0
    status: TransactionStatus = TransactionStatus.UNMATCHED


class AutoFix(BaseModel):
    fix_type: AutoFixType
    transaction_id: str
    description: str
    original_value: str
    corrected_value: str
    timestamp: datetime


class Escalation(BaseModel):
    transaction_id: str
    reason: EscalationReason
    description: str
    # Optional financial amount associated with this escalation.  Uses
    # Decimal to match Transaction.amount and prevent silent coercion loss.
    amount: Optional[Decimal] = None
    timestamp: datetime
    priority: str = "normal"

    @field_serializer("amount")
    def _serialize_amount(self, v: Optional[Decimal]) -> Optional[float]:
        return float(v) if v is not None else None


class ReconciliationRun(BaseModel):
    run_id: str = ""
    started_at: datetime
    completed_at: Optional[datetime] = None
    total_bank_transactions: int = 0
    total_ledger_transactions: int = 0
    matched: int = 0
    fuzzy_matched: int = 0
    escalated: int = 0
    auto_fixed: int = 0
    status: str = "IN_PROGRESS"

    def model_post_init(self, __context):
        if not self.run_id:
            self.run_id = str(uuid.uuid4())


class AuditLogEntry(BaseModel):
    run_id: str
    timestamp: datetime
    action: str
    details: str
    transaction_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Grouped match types (many-to-one and one-to-many settlement patterns)
# ---------------------------------------------------------------------------

class GroupedMatchPattern(str, Enum):
    """Direction of the grouped settlement."""
    ONE_TO_MANY = "ONE_BANK_MANY_LEDGER"   # single bank payment covers N ledger entries
    MANY_TO_ONE = "MANY_BANK_ONE_LEDGER"   # N bank payments together cover one ledger entry


class GroupedMatchTier(str, Enum):
    """Quality tier for a grouped match result."""
    GROUPED_EXACT = "TIER_2B_GROUPED_EXACT"       # sum difference ≤ rounding_tolerance
    GROUPED_FUZZY = "TIER_2C_GROUPED_FUZZY"       # sum difference ≤ rounding_tolerance × group_size
    GROUPED_AMBIGUOUS = "TIER_4_GROUPED_AMBIGUOUS"  # multiple valid groupings exist; requires review


class GroupedMatchResult(BaseModel):
    """
    Represents a many-to-one or one-to-many grouped settlement match.

    All grouped matches require human review; none are silently auto-accepted.

    Fields
    ------
    group_id:
        Stable UUID for this grouped match (used as the escalation transaction_id).
    pattern:
        Whether this is ONE_BANK_MANY_LEDGER or MANY_BANK_ONE_LEDGER.
    bank_transactions / ledger_transactions:
        The participating records on each side.
    tier:
        GROUPED_EXACT, GROUPED_FUZZY, or GROUPED_AMBIGUOUS.
    confidence:
        1.0 for exact sum match, proportionally lower for fuzzy.
    bank_total / ledger_total:
        Aggregate amounts for each side.
    amount_delta:
        |bank_total - ledger_total|
    date_range_days:
        Span in calendar days from the earliest to the latest transaction date
        across both sides.
    grouping_rationale:
        Plain-language explanation of why these records were grouped.
    requires_review:
        Always True — grouped matches are never silently accepted.
    alternative_group_count:
        How many other valid groupings were found for the same transactions.
        > 0 indicates the match was ambiguous before the best group was selected
        (or not selected, for GROUPED_AMBIGUOUS tier).
    """
    group_id: str = ""
    pattern: GroupedMatchPattern
    bank_transactions: List[Transaction]
    ledger_transactions: List[Transaction]
    tier: GroupedMatchTier
    confidence: float        # match quality ratio 0–1, not a financial amount
    bank_total: Decimal
    ledger_total: Decimal
    amount_delta: Decimal
    date_range_days: int
    grouping_rationale: str
    requires_review: bool = True
    alternative_group_count: int = 0

    @field_serializer("bank_total", "ledger_total", "amount_delta")
    def _serialize_totals(self, v: Decimal) -> float:
        return float(v)

    def model_post_init(self, __context) -> None:
        if not self.group_id:
            self.group_id = str(uuid.uuid4())

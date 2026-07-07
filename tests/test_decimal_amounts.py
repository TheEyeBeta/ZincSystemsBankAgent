"""
Tests for decimal-safe financial amount handling.

Verifies:
    1.  L2 parses amounts directly to Decimal (no intermediate float)
    2.  Transaction.amount is Decimal at runtime
    3.  ORM round-trip: Decimal persisted to Numeric column and read back
        without precision loss
    4.  Tolerance comparisons remain correct with Decimal amounts
    5.  GroupedMatchResult totals are Decimal (no silent float coercion)
    6.  JSON serialisation of Transaction / Escalation / ExceptionSummary
        emits numeric values (not quoted strings)
    7.  audit_service._canonical_payload handles Decimal values in payload dicts
    8.  Known float precision hazard is explicitly absent with Decimal parse path
    9.  L4 _escalate accepts Decimal amounts without coercion loss
    10. ExceptionSummary.amount is Decimal (from Numeric ORM column)

Remaining float usage (documented)
------------------------------------
- settings.rounding_tolerance — float; compared against Decimal via Python 3.2+
  mixed-type comparison (which is safe for comparisons but not arithmetic).
  Arithmetic boundaries in L3/_amount_confidence convert it via
  Decimal(str(tol)) before use.
- MatchResult.confidence / GroupedMatchResult.confidence — these are quality
  ratios (0.0–1.0), not financial amounts; float is appropriate.
- TransactionRecord.match_confidence ORM column — same reasoning; kept Float.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.layers.l2_normalisation import NormalisationLayer
from app.layers.l3_matching import MatchingEngine
from app.layers.l4_decision import DecisionLayer
from app.models.database import (
    Base,
    ReconciliationExceptionRecord,
    TransactionRecord,
    EscalationRecord,
)
from app.schemas.exceptions import ExceptionSummary
from app.schemas.transaction import (
    Escalation,
    EscalationReason,
    GroupedMatchPattern,
    GroupedMatchTier,
    GroupedMatchResult,
    Transaction,
    TransactionSource,
    TransactionStatus,
)
from app.services.audit_service import _canonical_payload
from app.services import exception_workflow as _wf


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

@pytest.fixture()
def db_session():
    """In-memory SQLite session, isolated per test."""
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()
    engine.dispose()


def _txn(amount, source=TransactionSource.BANK, d=date(2026, 1, 15)) -> Transaction:
    return Transaction(
        transaction_id=str(uuid.uuid4()),
        date=d,
        description="Test payment",
        amount=amount,
        source=source,
    )


# ---------------------------------------------------------------------------
# 1. L2 parses amounts as Decimal — no intermediate float
# ---------------------------------------------------------------------------

class TestL2ParseAmountDecimal:
    layer = NormalisationLayer()

    def test_whole_number_is_decimal(self):
        result = self.layer._parse_amount("1000", row_index=0)
        assert isinstance(result, Decimal)
        assert result == Decimal("1000")

    def test_two_decimal_places(self):
        result = self.layer._parse_amount("1234.56", row_index=0)
        assert isinstance(result, Decimal)
        assert result == Decimal("1234.56")

    def test_currency_symbol_stripped(self):
        result = self.layer._parse_amount("€500.00", row_index=0)
        assert isinstance(result, Decimal)
        assert result == Decimal("500.00")

    def test_thousands_separator_removed(self):
        result = self.layer._parse_amount("1,234.56", row_index=0)
        assert result == Decimal("1234.56")

    def test_parenthesised_negative(self):
        result = self.layer._parse_amount("(100.50)", row_index=0)
        assert result == Decimal("-100.50")

    def test_dr_suffix_negative(self):
        result = self.layer._parse_amount("250.00DR", row_index=0)
        assert result == Decimal("-250.00")

    def test_cr_suffix_positive(self):
        result = self.layer._parse_amount("250.00CR", row_index=0)
        assert result == Decimal("250.00")

    def test_known_float_hazard_absent(self):
        """
        The classic IEEE-754 hazard: float('0.1') + float('0.2') != 0.3.

        Via the Decimal parse path this must be exact.
        """
        a = self.layer._parse_amount("0.1", row_index=0)
        b = self.layer._parse_amount("0.2", row_index=0)
        assert a + b == Decimal("0.3"), (
            "0.1 + 0.2 must equal 0.3 exactly when parsed as Decimal"
        )

    def test_financial_rounding_exact(self):
        """
        0.1 + 0.1 + 0.1 should be exactly 0.3, not the float approximation
        0.30000000000000004.
        """
        tenth = self.layer._parse_amount("0.1", row_index=0)
        assert tenth + tenth + tenth == Decimal("0.3")


# ---------------------------------------------------------------------------
# 2. Transaction.amount is Decimal at runtime
# ---------------------------------------------------------------------------

class TestTransactionAmountType:
    def test_amount_is_decimal_when_passed_as_float(self):
        """Pydantic coerces float input to Decimal via str() — no precision loss."""
        txn = _txn(500.00)
        assert isinstance(txn.amount, Decimal)

    def test_amount_is_decimal_when_passed_as_decimal(self):
        txn = _txn(Decimal("500.00"))
        assert isinstance(txn.amount, Decimal)

    def test_amount_is_decimal_when_passed_as_string_decimal(self):
        txn = Transaction(
            date=date(2026, 1, 1),
            description="Test",
            amount="123.45",
            source=TransactionSource.BANK,
        )
        assert isinstance(txn.amount, Decimal)
        assert txn.amount == Decimal("123.45")

    def test_json_serialises_amount_as_number_not_string(self):
        """
        The field_serializer converts Decimal to float so JSON output contains
        a numeric value, not a quoted string.  API consumers must not break.
        """
        txn = _txn(Decimal("1500.25"))
        payload = json.loads(txn.model_dump_json())
        assert isinstance(payload["amount"], (int, float)), (
            "amount must be a JSON number, not a string"
        )
        assert payload["amount"] == pytest.approx(1500.25)


# ---------------------------------------------------------------------------
# 3. ORM round-trip: Numeric column preserves Decimal precision
# ---------------------------------------------------------------------------

class TestOrmDecimalRoundTrip:
    def test_transaction_record_amount_roundtrip(self, db_session):
        """Decimal written to Numeric column must be read back as Decimal."""
        amount = Decimal("9999.9999")
        row = TransactionRecord(
            transaction_id=str(uuid.uuid4()),
            run_id="run-001",
            date=date(2026, 1, 1),
            description="Round-trip test",
            amount=amount,
            source="BANK",
        )
        db_session.add(row)
        db_session.commit()
        db_session.expire(row)

        fetched = db_session.get(TransactionRecord, row.transaction_id)
        assert isinstance(fetched.amount, Decimal), (
            "ORM must return Decimal for Numeric column"
        )
        assert fetched.amount == amount, (
            f"Round-trip precision loss: stored {amount}, read back {fetched.amount}"
        )

    def test_escalation_record_amount_roundtrip(self, db_session):
        from datetime import datetime
        amount = Decimal("15000.01")
        row = EscalationRecord(
            run_id="run-001",
            transaction_id="txn-001",
            reason="AMOUNT_DISCREPANCY",
            description="Test escalation",
            amount=amount,
            timestamp=datetime.utcnow(),
        )
        db_session.add(row)
        db_session.commit()
        db_session.expire(row)

        fetched = db_session.get(EscalationRecord, row.id)
        assert isinstance(fetched.amount, Decimal)
        assert fetched.amount == amount

    def test_exception_record_amount_roundtrip(self, db_session):
        amount = Decimal("250.75")
        exc = ReconciliationExceptionRecord(
            id=str(uuid.uuid4()),
            run_id="run-001",
            transaction_id="txn-001",
            exception_reason="AMOUNT_DISCREPANCY",
            description="Rounding test",
            severity="normal",
            amount=amount,
            status="OPEN",
        )
        from datetime import datetime
        exc.created_at = datetime.utcnow()
        exc.updated_at = datetime.utcnow()
        db_session.add(exc)
        db_session.commit()
        db_session.expire(exc)

        fetched = db_session.get(ReconciliationExceptionRecord, exc.id)
        assert isinstance(fetched.amount, Decimal)
        assert fetched.amount == amount

    def test_null_amount_roundtrip(self, db_session):
        """NULL amounts must round-trip as None, not zero."""
        from datetime import datetime
        row = EscalationRecord(
            run_id="run-001",
            transaction_id="txn-001",
            reason="INGESTION_FAILURE",
            description="No amount",
            amount=None,
            timestamp=datetime.utcnow(),
        )
        db_session.add(row)
        db_session.commit()
        db_session.expire(row)

        fetched = db_session.get(EscalationRecord, row.id)
        assert fetched.amount is None


# ---------------------------------------------------------------------------
# 4. Tolerance comparisons behave correctly with Decimal amounts
# ---------------------------------------------------------------------------

class TestToleranceComparisons:
    """
    Verify that the matching-engine tolerance logic produces the same results
    as before but now operates on Decimal amounts.
    """
    engine = MatchingEngine()

    def _bank(self, amount_str: str) -> Transaction:
        return _txn(Decimal(amount_str), source=TransactionSource.BANK)

    def _ledger(self, amount_str: str) -> Transaction:
        return _txn(Decimal(amount_str), source=TransactionSource.LEDGER)

    def test_identical_decimal_amounts_are_exact_tier(self):
        from app.schemas.transaction import MatchTier
        one_to_one, _ = self.engine.match_transactions(
            [self._bank("500.00")],
            [self._ledger("500.00")],
        )
        assert one_to_one[0].tier == MatchTier.EXACT
        assert one_to_one[0].confidence == pytest.approx(1.0)

    def test_amount_within_tolerance_is_tolerance_match(self):
        from app.schemas.transaction import MatchTier
        # 500.01 - 500.00 = 0.01 < rounding_tolerance (0.02)
        one_to_one, _ = self.engine.match_transactions(
            [self._bank("500.01")],
            [self._ledger("500.00")],
        )
        assert one_to_one[0].tier == MatchTier.TOLERANCE_MATCH
        assert one_to_one[0].confidence < 1.0

    def test_amount_beyond_tolerance_is_unmatched(self):
        from app.schemas.transaction import MatchTier
        # 500.05 - 500.00 = 0.05 > rounding_tolerance (0.02)
        one_to_one, _ = self.engine.match_transactions(
            [self._bank("500.05")],
            [self._ledger("500.00")],
        )
        assert one_to_one[0].tier in (MatchTier.FUZZY, MatchTier.NONE)


# ---------------------------------------------------------------------------
# 5. GroupedMatchResult totals are Decimal
# ---------------------------------------------------------------------------

class TestGroupedMatchResultDecimalTotals:
    def test_bank_total_is_decimal(self):
        engine = MatchingEngine()
        d = date(2026, 1, 15)
        bank = [_txn(Decimal("1000.00"), source=TransactionSource.BANK, d=d)]
        ledger = [
            _txn(Decimal("600.00"), source=TransactionSource.LEDGER, d=d),
            _txn(Decimal("400.00"), source=TransactionSource.LEDGER, d=d),
        ]
        _, grouped = engine.match_transactions(bank, ledger)
        assert len(grouped) == 1
        grp = grouped[0]
        assert isinstance(grp.bank_total, Decimal)
        assert isinstance(grp.ledger_total, Decimal)
        assert isinstance(grp.amount_delta, Decimal)

    def test_exact_sum_delta_is_zero_decimal(self):
        engine = MatchingEngine()
        d = date(2026, 1, 15)
        bank = [_txn(Decimal("1000.00"), source=TransactionSource.BANK, d=d)]
        ledger = [
            _txn(Decimal("600.00"), source=TransactionSource.LEDGER, d=d),
            _txn(Decimal("400.00"), source=TransactionSource.LEDGER, d=d),
        ]
        _, grouped = engine.match_transactions(bank, ledger)
        assert grouped[0].amount_delta == Decimal("0")

    def test_grouped_result_json_serialises_totals_as_numbers(self):
        """bank_total / ledger_total / amount_delta must be JSON numbers."""
        grp = GroupedMatchResult(
            pattern=GroupedMatchPattern.ONE_TO_MANY,
            bank_transactions=[_txn(Decimal("500.00"), source=TransactionSource.BANK)],
            ledger_transactions=[
                _txn(Decimal("300.00"), source=TransactionSource.LEDGER),
                _txn(Decimal("200.00"), source=TransactionSource.LEDGER),
            ],
            tier=GroupedMatchTier.GROUPED_EXACT,
            confidence=1.0,
            bank_total=Decimal("500.00"),
            ledger_total=Decimal("500.00"),
            amount_delta=Decimal("0"),
            date_range_days=0,
            grouping_rationale="test",
        )
        payload = json.loads(grp.model_dump_json())
        assert isinstance(payload["bank_total"], (int, float))
        assert isinstance(payload["ledger_total"], (int, float))
        assert isinstance(payload["amount_delta"], (int, float))


# ---------------------------------------------------------------------------
# 6. Escalation.amount is Decimal and serialises as JSON number
# ---------------------------------------------------------------------------

class TestEscalationAmountDecimal:
    def test_escalation_amount_is_decimal(self):
        esc = Escalation(
            transaction_id="txn-001",
            reason=EscalationReason.AMOUNT_DISCREPANCY,
            description="Test",
            amount=Decimal("150.75"),
            timestamp=__import__("datetime").datetime.utcnow(),
        )
        assert isinstance(esc.amount, Decimal)
        assert esc.amount == Decimal("150.75")

    def test_escalation_amount_coerced_from_float(self):
        """Float input coerced to Decimal via Pydantic — no hidden imprecision."""
        esc = Escalation(
            transaction_id="txn-001",
            reason=EscalationReason.AMOUNT_DISCREPANCY,
            description="Test",
            amount=150.75,
            timestamp=__import__("datetime").datetime.utcnow(),
        )
        assert isinstance(esc.amount, Decimal)

    def test_escalation_json_serialises_amount_as_number(self):
        esc = Escalation(
            transaction_id="txn-001",
            reason=EscalationReason.UNMATCHED_BANK_TRANSACTION,
            description="Test",
            amount=Decimal("999.99"),
            timestamp=__import__("datetime").datetime.utcnow(),
        )
        payload = json.loads(esc.model_dump_json())
        assert isinstance(payload["amount"], (int, float))
        assert payload["amount"] == pytest.approx(999.99)

    def test_none_amount_serialises_as_null(self):
        esc = Escalation(
            transaction_id="txn-001",
            reason=EscalationReason.INGESTION_FAILURE,
            description="Test",
            amount=None,
            timestamp=__import__("datetime").datetime.utcnow(),
        )
        payload = json.loads(esc.model_dump_json())
        assert payload["amount"] is None


# ---------------------------------------------------------------------------
# 7. audit_service._canonical_payload handles Decimal in payloads
# ---------------------------------------------------------------------------

class TestCanonicalPayloadDecimal:
    def test_decimal_in_payload_serialises_without_error(self):
        payload = {"amount": Decimal("500.00"), "description": "test"}
        result = _canonical_payload(payload)
        parsed = json.loads(result)
        assert parsed["amount"] == pytest.approx(500.00)

    def test_none_decimal_in_payload(self):
        payload = {"amount": None}
        result = _canonical_payload(payload)
        parsed = json.loads(result)
        assert parsed["amount"] is None

    def test_canonical_form_is_deterministic_for_decimal(self):
        """Two calls with the same Decimal value must produce identical strings."""
        payload_a = {"amount": Decimal("1234.56"), "run_id": "abc"}
        payload_b = {"run_id": "abc", "amount": Decimal("1234.56")}
        # sort_keys=True makes order irrelevant
        assert _canonical_payload(payload_a) == _canonical_payload(payload_b)

    def test_decimal_and_float_produce_same_canonical_form_for_round_values(self):
        """
        For amounts with exact float representations (e.g. 500.0), the
        canonical form must be the same whether the payload carries a Decimal
        or a float.  This preserves hash-chain compatibility for payloads
        built from function parameters (still float) vs ORM reads (Decimal).
        """
        canonical_float = _canonical_payload({"amount": 500.0})
        canonical_decimal = _canonical_payload({"amount": Decimal("500.0")})
        assert canonical_float == canonical_decimal


# ---------------------------------------------------------------------------
# 8. ExceptionSummary.amount reflects the Numeric ORM column (Decimal)
# ---------------------------------------------------------------------------

class TestExceptionSummaryDecimal:
    def test_exception_summary_amount_from_orm_is_decimal(self, db_session):
        """
        Verify the full chain: create exception → read ORM row → validate
        into ExceptionSummary Pydantic model → amount is Decimal.
        """
        exc = _wf.create_exception(
            db_session,
            run_id=str(uuid.uuid4()),
            transaction_id=str(uuid.uuid4()),
            exception_reason="AMOUNT_DISCREPANCY",
            description="Decimal round-trip test",
            severity="normal",
            amount=Decimal("789.12"),
        )
        db_session.commit()

        row = db_session.get(ReconciliationExceptionRecord, exc.id)
        summary = ExceptionSummary.model_validate(row)
        assert isinstance(summary.amount, Decimal)
        assert summary.amount == Decimal("789.12")

    def test_exception_summary_json_serialises_amount_as_number(self, db_session):
        exc = _wf.create_exception(
            db_session,
            run_id=str(uuid.uuid4()),
            transaction_id=str(uuid.uuid4()),
            exception_reason="UNMATCHED_BANK_TRANSACTION",
            description="JSON serialise test",
            amount=Decimal("42.00"),
        )
        db_session.commit()

        row = db_session.get(ReconciliationExceptionRecord, exc.id)
        summary = ExceptionSummary.model_validate(row)
        payload = json.loads(summary.model_dump_json())
        assert isinstance(payload["amount"], (int, float)), (
            "ExceptionSummary.amount must serialise as a JSON number"
        )


# ---------------------------------------------------------------------------
# 9. L4 _escalate accepts Decimal amounts
# ---------------------------------------------------------------------------

class TestL4EscalateDecimal:
    def test_escalate_with_decimal_amount_does_not_coerce_to_float(self):
        """
        DecisionLayer._escalate must preserve Decimal amounts — no implicit
        Pydantic coercion from Decimal → float (which was the old behaviour).
        """
        layer = DecisionLayer()
        esc = layer._escalate(
            transaction_id="txn-001",
            reason=EscalationReason.AMOUNT_DISCREPANCY,
            description="Test escalation with Decimal",
            amount=Decimal("1234.56"),
        )
        assert isinstance(esc.amount, Decimal), (
            "Escalation.amount must remain Decimal after _escalate()"
        )
        assert esc.amount == Decimal("1234.56")


# ---------------------------------------------------------------------------
# 10. Float columns that are intentionally NOT changed
# ---------------------------------------------------------------------------

class TestRemainingFloatUsageDocumented:
    """
    Guard test: confirms that fields intentionally kept as float are still
    float.  If any of these start returning Decimal, it indicates an
    unintended change.
    """

    def test_match_result_confidence_is_float(self):
        """confidence is a quality ratio, not a financial amount."""
        from app.schemas.transaction import MatchResult, MatchTier
        txn = _txn(Decimal("100.00"))
        mr = MatchResult(
            bank_transaction=txn,
            ledger_transaction=None,
            tier=MatchTier.NONE,
            confidence=0.95,
            status=TransactionStatus.UNMATCHED,
        )
        assert isinstance(mr.confidence, float)

    def test_grouped_match_confidence_is_float(self):
        grp = GroupedMatchResult(
            pattern=GroupedMatchPattern.MANY_TO_ONE,
            bank_transactions=[_txn(Decimal("500.00"), source=TransactionSource.BANK)],
            ledger_transactions=[_txn(Decimal("500.00"), source=TransactionSource.LEDGER)],
            tier=GroupedMatchTier.GROUPED_EXACT,
            confidence=1.0,
            bank_total=Decimal("500.00"),
            ledger_total=Decimal("500.00"),
            amount_delta=Decimal("0"),
            date_range_days=0,
            grouping_rationale="test",
        )
        assert isinstance(grp.confidence, float)

    def test_transaction_record_match_confidence_column_is_float(self, db_session):
        """match_confidence is a ratio stored as Float — intentional."""
        row = TransactionRecord(
            transaction_id=str(uuid.uuid4()),
            run_id="run-001",
            date=date(2026, 1, 1),
            description="Conf test",
            amount=Decimal("100.00"),
            source="BANK",
            match_confidence=0.95,
        )
        db_session.add(row)
        db_session.commit()
        db_session.expire(row)

        fetched = db_session.get(TransactionRecord, row.transaction_id)
        assert isinstance(fetched.match_confidence, float)

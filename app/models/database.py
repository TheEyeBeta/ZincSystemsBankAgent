from sqlalchemy import (
   Column, String, Float, Numeric, Date, DateTime, Enum as SQLEnum,
   Text, Integer, BigInteger, create_engine, ForeignKey, UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings
import enum

Base = declarative_base()


class TransactionSourceDB(str, enum.Enum):
    BANK = "BANK"
    LEDGER = "LEDGER"


class TransactionStatusDB(str, enum.Enum):
    UNMATCHED = "UNMATCHED"
    MATCHED = "MATCHED"
    DISCREPANCY = "DISCREPANCY"
    ESCALATED = "ESCALATED"
    FUZZY_MATCH = "FUZZY_MATCH"


class ExceptionStatus(str, enum.Enum):
    OPEN = "OPEN"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    OVERRIDDEN = "OVERRIDDEN"


class ActionType(str, enum.Enum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    OVERRIDE = "OVERRIDE"


class TransactionRecord(Base):
    """
    Legacy schema — no active app code writes to this table.

    Retained because test_decimal_amounts.py uses this model to verify that
    Numeric(18,4) and Float ORM columns correctly round-trip Decimal values.
    Do not add new business logic here; prefer ReconciliationExceptionRecord
    for any new work.
    """
    __tablename__ = "transactions"

    transaction_id = Column(String, primary_key=True)
    run_id = Column(String, nullable=False, index=True)
    date = Column(Date, nullable=False)
    description = Column(Text, nullable=False)
    amount = Column(Numeric(precision=18, scale=4), nullable=False)
    source = Column(String, nullable=False)
    status = Column(String, nullable=False, default="UNMATCHED")
    original_reference = Column(String, nullable=True)
    matched_with = Column(String, nullable=True)
    match_tier = Column(String, nullable=True)
    match_confidence = Column(Float, nullable=True)  # ratio 0–1, not a financial amount


class ReconciliationRunRecord(Base):
    __tablename__ = "reconciliation_runs"

    run_id = Column(String, primary_key=True)
    started_at = Column(DateTime, nullable=False)
    completed_at = Column(DateTime, nullable=True)
    total_bank_transactions = Column(Integer, default=0)
    total_ledger_transactions = Column(Integer, default=0)
    matched = Column(Integer, default=0)
    fuzzy_matched = Column(Integer, default=0)
    escalated = Column(Integer, default=0)
    auto_fixed = Column(Integer, default=0)
    status = Column(String, default="IN_PROGRESS")


class EscalationRecord(Base):
    """
    Legacy schema — no active app code writes to this table.

    Retained because test_decimal_amounts.py uses this model to verify that
    Numeric(18,4) ORM columns correctly round-trip Decimal values including
    NULL amounts.  Do not add new business logic here.
    """
    __tablename__ = "escalations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, nullable=False, index=True)
    transaction_id = Column(String, nullable=False)
    reason = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    amount = Column(Numeric(precision=18, scale=4), nullable=True)
    timestamp = Column(DateTime, nullable=False)
    priority = Column(String, default="normal")
    resolved = Column(String, default="false")


class ReconciliationExceptionRecord(Base):
    """
    Persisted exception queue entry created from bank reconciliation escalations.

    An exception is opened whenever L4 produces an escalation that requires
    human review.  It remains OPEN until a human actor approves, rejects, or
    overrides it.  Repeated reconciliation runs each create fresh exception
    rows; old rows are never mutated by new runs.
    """
    __tablename__ = "reconciliation_exceptions"

    id = Column(String, primary_key=True)          # UUID string
    run_id = Column(String, nullable=False, index=True)
    transaction_id = Column(String, nullable=False)
    exception_reason = Column(String, nullable=False)  # mirrors EscalationReason value
    description = Column(Text, nullable=False)
    severity = Column(String, nullable=False, default="normal")
    amount = Column(Numeric(precision=18, scale=4), nullable=True)
    status = Column(String, nullable=False, default=ExceptionStatus.OPEN.value)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    closed_at = Column(DateTime, nullable=True)


class ApprovalActionRecord(Base):
    """
    Immutable record of a single human action (approve/reject/override)
    taken against a ReconciliationException.

    Records are never updated; a new row is inserted for every action.
    """
    __tablename__ = "approval_actions"

    id = Column(String, primary_key=True)          # UUID string
    exception_id = Column(String, ForeignKey("reconciliation_exceptions.id"), nullable=False, index=True)
    run_id = Column(String, nullable=False, index=True)
    action_type = Column(String, nullable=False)   # ActionType value
    actor_id = Column(String, nullable=False)
    actor_display_name = Column(String, nullable=False)
    actor_role = Column(String, nullable=False)
    reason = Column(Text, nullable=False)
    payload_json = Column(Text, nullable=True)      # JSON string for override details
    created_at = Column(DateTime, nullable=False)


# ---------------------------------------------------------------------------
# Tamper-evident audit event store
# ---------------------------------------------------------------------------

class AuditEventRecord(Base):
    """
    Append-only, tamper-evident audit event.

    Every significant state transition in any workflow (bank reconciliation,
    invoice, VAT, payroll) is recorded here.  Rows are NEVER updated or
    deleted.

    Hash chain
    ----------
    Within each workflow_run_id the events form a SHA-256 hash chain:

        event_hash = SHA-256(
            event_id | workflow_type | workflow_run_id | target_entity_id
            | target_entity_type | actor_id | event_type | timestamp_iso
            | canonical_payload_json | previous_hash
        )

    The first event in a run uses GENESIS_HASH as previous_hash.
    sequence_number is a monotonically increasing integer per run, starting
    at 1, so ordering is unambiguous even if clock skew occurs.
    """
    __tablename__ = "audit_events"

    # Primary key — stable external ID
    event_id = Column(String, primary_key=True)

    # Workflow context
    workflow_type = Column(String, nullable=False, index=True)   # e.g. "bank_reconciliation"
    workflow_run_id = Column(String, nullable=False, index=True)

    # Ordering within this run (1-based, monotonic)
    sequence_number = Column(Integer, nullable=False)

    # What entity this event describes
    target_entity_id = Column(String, nullable=False, index=True)
    target_entity_type = Column(String, nullable=False)          # "run" | "match" | "escalation" | "exception" | "action"

    # Who triggered the event
    actor_id = Column(String, nullable=False)                    # user UUID or "SYSTEM"
    actor_display_name = Column(String, nullable=False)

    # What happened
    event_type = Column(String, nullable=False, index=True)

    # When it happened (UTC)
    timestamp = Column(DateTime, nullable=False)

    # Structured payload (JSON string)
    payload_json = Column(Text, nullable=False, default="{}")

    # Tamper-evident hash chain
    previous_event_id = Column(String, nullable=True)            # NULL for genesis event of a run
    previous_hash = Column(String, nullable=False)               # 64-hex SHA-256; GENESIS_HASH for genesis
    event_hash = Column(String, nullable=False)                  # 64-hex SHA-256 of canonical fields

    __table_args__ = (
        UniqueConstraint("workflow_run_id", "sequence_number", name="uq_audit_run_seq"),
    )


def get_engine():
    return create_engine(settings.database_url)


def get_session():
    engine = get_engine()
    Session = sessionmaker(bind=engine)
    return Session()


def init_db():
    engine = get_engine()
    Base.metadata.create_all(engine)


# ---------------------------------------------------------------------------
# SQLite local / test session helpers
# ---------------------------------------------------------------------------
# The engine and session factory are created at module-import time as pure
# Python objects.  SQLAlchemy's create_engine() is lazy: it does NOT open a
# connection or create the database file until an actual query is executed.
# Table creation (DDL) happens only when init_sqlite_db() is called
# explicitly — typically from the application startup hook in main.py.
# This means importing this module is always a safe, side-effect-free
# operation.

_sqlite_engine = create_engine(
    "sqlite:///zinc_local.db",
    connect_args={"check_same_thread": False},
)
_SqliteSessionFactory = sessionmaker(bind=_sqlite_engine)


def init_sqlite_db() -> None:
    """Create all ORM-mapped tables in the SQLite database.

    Must be called once before the application begins handling requests.
    It is safe to call multiple times — ``Base.metadata.create_all`` is
    idempotent (existing tables are not modified or dropped).

    Wire this into application startup (e.g. FastAPI's ``lifespan``) so
    that the schema is ready before the first request arrives.  Do NOT
    call this at module import time.
    """
    Base.metadata.create_all(_sqlite_engine)


def get_sqlite_session():
    """Return a session backed by the module-level SQLite engine.

    init_sqlite_db() must have been called before this function is used
    for the first time, otherwise queries will fail with "no such table".
    In tests, inject an in-memory session via FastAPI's dependency-override
    mechanism rather than calling this function directly.
    """
    return _SqliteSessionFactory()

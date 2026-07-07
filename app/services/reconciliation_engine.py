"""
Reconciliation Engine - Orchestrates all 5 layers of the Bank Reconciliation Agent.

This is the core service that drives a reconciliation run from ingestion through
to report generation. It coordinates L1-L5 in sequence, enforcing the rule that
no layer reaches across the stack.
"""

from datetime import datetime
from decimal import Decimal
from typing import Optional, List
import json
import os
import uuid

from app.layers.l1_ingestion import IngestionLayer, IngestionError
from app.layers.l2_normalisation import NormalisationLayer, NormalisationError
from app.layers.l3_matching import MatchingEngine
from app.layers.l4_decision import DecisionLayer, AnomalyDetectedError
from app.layers.l5_output import OutputLayer
from app.models.database import ReconciliationRunRecord
from app.services.llm_matcher import clear_cache as _clear_llm_cache
from app.schemas.transaction import (
    ReconciliationRun, TransactionStatus, EscalationReason, AutoFixType
)

from app.services.exception_workflow import create_exception as _create_exception  # noqa: F401
from app.services import audit_service as _audit
from app.services.audit_service import AuditEventType, WorkflowType

_WORKFLOW = WorkflowType.BANK_RECONCILIATION.value
_SYSTEM_ACTOR_ID = "SYSTEM"
_SYSTEM_ACTOR_NAME = "ReconciliationEngine"


class ReconciliationResult:
    """Container for the full result of a reconciliation run."""

    def __init__(self):
        self.run: Optional[ReconciliationRun] = None
        self.report_path: Optional[str] = None
        self.audit_log_path: Optional[str] = None
        self.notification_text: Optional[str] = None
        self.success: bool = False
        self.error: Optional[str] = None
        self.escalation_count: int = 0
        self.auto_fix_count: int = 0
        self.match_count: int = 0
        # IDs of ReconciliationExceptionRecord rows created for this run.
        # Populated only when run_reconciliation is called with a db_session.
        self.exception_ids: List[str] = []


class ReconciliationEngine:
    """
    Orchestrates the full reconciliation pipeline.

    Usage:
        engine = ReconciliationEngine()
        result = engine.run_reconciliation(bank_file, ledger_file, output_dir)
    """

    def __init__(self):
        self.l1 = IngestionLayer()
        self.l2 = NormalisationLayer()
        self.l3 = MatchingEngine()
        self.l4 = DecisionLayer()
        self.l5 = OutputLayer()
        self._last_grouped_results: list = []

    def _write_json_log(
        self,
        run: "ReconciliationRun",
        bank_file_path: str,
        ledger_file_path: str,
        escalations: List = None,
    ) -> str:
        """Write a JSON log file for this reconciliation run to /logs."""
        logs_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs")
        os.makedirs(logs_dir, exist_ok=True)

        timestamp = run.started_at.strftime("%Y%m%d_%H%M%S")
        bank_name = os.path.splitext(os.path.basename(bank_file_path))[0]
        filename = f"{bank_name}_{timestamp}.json"
        filepath = os.path.join(logs_dir, filename)

        # Ensure uniqueness — never overwrite
        counter = 1
        while os.path.exists(filepath):
            filename = f"{bank_name}_{timestamp}_{counter}.json"
            filepath = os.path.join(logs_dir, filename)
            counter += 1

        duration = 0.0
        if run.completed_at and run.started_at:
            duration = round((run.completed_at - run.started_at).total_seconds(), 2)

        escalation_list = []
        for esc in (escalations or []):
            escalation_list.append({
                "transaction_id": esc.transaction_id,
                "reason": esc.reason.value if hasattr(esc.reason, "value") else str(esc.reason),
                "description": esc.description,
                "amount": esc.amount,
                "priority": esc.priority,
            })

        grouped_summary = []
        for grp in (getattr(self, "_last_grouped_results", []) or []):
            grouped_summary.append({
                "group_id": grp.group_id,
                "pattern": grp.pattern.value,
                "tier": grp.tier.value,
                "bank_total": grp.bank_total,
                "ledger_total": grp.ledger_total,
                "amount_delta": grp.amount_delta,
                "bank_transaction_count": len(grp.bank_transactions),
                "ledger_transaction_count": len(grp.ledger_transactions),
                "rationale": grp.grouping_rationale,
            })

        log_data = {
            "run_id": run.run_id,
            "bank_statement_file": os.path.basename(bank_file_path),
            "ledger_file": os.path.basename(ledger_file_path),
            "started_at": run.started_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "duration_seconds": duration,
            "total_bank_transactions": run.total_bank_transactions,
            "total_ledger_transactions": run.total_ledger_transactions,
            "matched": run.matched,
            "fuzzy_matched": run.fuzzy_matched,
            "auto_fixed": run.auto_fixed,
            "escalated": run.escalated,
            "status": run.status,
            "escalations": escalation_list,
            "grouped_matches": grouped_summary,
        }

        def _decimal_default(obj):
            if isinstance(obj, Decimal):
                return float(obj)
            raise TypeError(f"Object of type {type(obj)!r} is not JSON serializable")

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(log_data, f, indent=2, ensure_ascii=False, default=_decimal_default)

        return filepath

    def run_reconciliation(
        self,
        bank_file_path: str,
        ledger_file_path: str,
        output_dir: str = ".",
        db_session=None,
    ) -> ReconciliationResult:
        """
        Execute a full reconciliation run across all 5 layers.

        Transaction ownership
        ---------------------
        When ``db_session`` is provided this method is the **sole owner** of
        every ``commit()`` and ``rollback()`` for the run.  Helper functions
        (``create_exception``, ``record_event``, etc.) only call
        ``session.flush()`` so that all DB writes land in a single transaction
        that is committed atomically at each explicit exit point below.

        This means:
        - Every exit path (success, ingestion failure, normalisation failure,
          anomaly halt) ends with exactly one ``try: commit() / except:
          rollback(); raise`` block inside the ``if db_session is not None``
          guard.
        - Callers that wrap ``run_reconciliation`` inside their own transaction
          (e.g. tests that want to inspect the session before committing) can
          rely on all writes being flushed but not yet finalised until this
          method's commit fires.

        Args:
            bank_file_path: Path to the bank statement file (CSV/PDF/OFX).
            ledger_file_path: Path to the internal ledger file (CSV/XLSX).
            output_dir: Directory to write report and audit log files.
            db_session: Optional SQLAlchemy session.  When provided, exception
                queue rows and audit events are persisted.

        Returns:
            ReconciliationResult with all outputs and metadata.
        """
        # Clear the LLM cache at the start of every run so description pairs
        # from a previous run never influence this one.  The LRU cap in
        # llm_matcher also prevents unbounded growth within a single run.
        _clear_llm_cache()

        result = ReconciliationResult()
        run = ReconciliationRun(
            run_id=str(uuid.uuid4()),
            started_at=datetime.utcnow(),
        )
        result.run = run

        _run_record = None
        if db_session is not None:
            _run_record = ReconciliationRunRecord(
                run_id=run.run_id,
                started_at=run.started_at,
                status="IN_PROGRESS",
                total_bank_transactions=0,
                total_ledger_transactions=0,
                matched=0,
                fuzzy_matched=0,
                escalated=0,
                auto_fixed=0,
            )
            db_session.add(_run_record)
            db_session.flush()

        # Build output file prefix: {bank_filename}_{YYYYMMDD_HHMMSS}
        bank_name = os.path.splitext(os.path.basename(bank_file_path))[0]
        ts = run.started_at.strftime("%Y%m%d_%H%M%S")
        output_prefix = f"{bank_name}_{ts}"

        self.l5.log_action(run.run_id, "RUN_STARTED",
                           f"Reconciliation run started for bank={bank_file_path}, ledger={ledger_file_path}")

        def _audit_event(event_type, target_entity_id=None, target_entity_type="run", payload=None):
            """Emit an audit event when a DB session is available."""
            if db_session is None:
                return
            _audit.record_event(
                db_session,
                workflow_type=_WORKFLOW,
                workflow_run_id=run.run_id,
                target_entity_id=target_entity_id or run.run_id,
                target_entity_type=target_entity_type,
                actor_id=_SYSTEM_ACTOR_ID,
                actor_display_name=_SYSTEM_ACTOR_NAME,
                event_type=event_type,
                payload=payload or {},
            )

        _audit_event(
            AuditEventType.RUN_CREATED,
            payload={
                "bank_file": os.path.basename(bank_file_path),
                "ledger_file": os.path.basename(ledger_file_path),
                "started_at": run.started_at.isoformat(),
            },
        )

        # --- L1: Ingestion ---
        try:
            self.l5.log_action(run.run_id, "L1_INGESTION", "Ingesting bank statement")
            bank_df = self.l1.ingest_bank_statement(bank_file_path)

            self.l5.log_action(run.run_id, "L1_INGESTION", "Ingesting ledger")
            ledger_df = self.l1.ingest_ledger(ledger_file_path)
        except IngestionError as e:
            self.l5.log_action(run.run_id, "L1_FAILURE", f"Ingestion failed: {e}")
            run.status = "FAILED"
            run.completed_at = datetime.utcnow()
            result.error = f"Ingestion failed: {e}"

            _audit_event(
                AuditEventType.RUN_FAILED,
                payload={"reason": "INGESTION_FAILURE", "error": str(e)},
            )

            # Escalate ingestion failure
            self.l4.escalations.clear()
            from app.schemas.transaction import Escalation
            self.l4.escalations.append(Escalation(
                transaction_id="N/A",
                reason=EscalationReason.INGESTION_FAILURE,
                description=str(e),
                timestamp=datetime.utcnow(),
                priority="high",
            ))
            result.escalation_count = 1
            result.notification_text = self.l5.format_client_notification(self.l4.escalations)

            if db_session is not None:
                result.exception_ids = self._persist_exceptions(
                    db_session, run.run_id, self.l4.escalations
                )
                _audit_event(
                    AuditEventType.ESCALATION_CREATED,
                    target_entity_id="N/A",
                    target_entity_type="escalation",
                    payload={"reason": EscalationReason.INGESTION_FAILURE.value, "description": str(e)},
                )
                if _run_record is not None:
                    _run_record.completed_at = run.completed_at
                    _run_record.status = "FAILED"
                    db_session.flush()
                # Single commit for the entire failure-path transaction:
                # RUN_CREATED, RUN_FAILED, exception row, EXCEPTION_CREATED,
                # and ESCALATION_CREATED audit events all land atomically.
                try:
                    db_session.commit()
                except Exception:
                    db_session.rollback()
                    raise

            # Still generate audit log
            result.audit_log_path = self.l5.generate_audit_log_report(
                run.run_id, f"{output_dir}/audit_log_{output_prefix}.csv"
            )
            result.run = run
            self._write_json_log(run, bank_file_path, ledger_file_path, self.l4.escalations)
            return result

        # --- L2: Normalisation ---
        try:
            self.l5.log_action(run.run_id, "L2_NORMALISATION", "Normalising bank transactions")
            bank_transactions = self.l2.normalise_bank_transactions(bank_df)

            self.l5.log_action(run.run_id, "L2_NORMALISATION", "Normalising ledger transactions")
            ledger_transactions = self.l2.normalise_ledger_transactions(ledger_df)

            # Detect duplicates in ledger
            duplicates = self.l2.detect_duplicates(ledger_transactions)
            if duplicates:
                self.l5.log_action(
                    run.run_id, "L2_DUPLICATES",
                    f"Detected {len(duplicates)} duplicate entries in ledger"
                )
        except NormalisationError as e:
            self.l5.log_action(run.run_id, "L2_FAILURE", f"Normalisation failed: {e}")
            run.status = "FAILED"
            run.completed_at = datetime.utcnow()
            result.error = f"Normalisation failed: {e}"

            _audit_event(
                AuditEventType.RUN_FAILED,
                payload={"reason": "NORMALISATION_FAILURE", "error": str(e)},
            )

            # Escalate normalisation failure (mirrors ingestion failure pattern)
            self.l4.escalations.clear()
            from app.schemas.transaction import Escalation
            self.l4.escalations.append(Escalation(
                transaction_id="N/A",
                reason=EscalationReason.NORMALISATION_FAILURE,
                description=str(e),
                timestamp=datetime.utcnow(),
                priority="high",
            ))
            result.escalation_count = 1
            result.notification_text = self.l5.format_client_notification(self.l4.escalations)

            if db_session is not None:
                result.exception_ids = self._persist_exceptions(
                    db_session, run.run_id, self.l4.escalations
                )
                _audit_event(
                    AuditEventType.ESCALATION_CREATED,
                    target_entity_id="N/A",
                    target_entity_type="escalation",
                    payload={"reason": EscalationReason.NORMALISATION_FAILURE.value, "description": str(e)},
                )
                if _run_record is not None:
                    _run_record.completed_at = run.completed_at
                    _run_record.status = "FAILED"
                    db_session.flush()
                # Single commit for the entire normalisation-failure transaction.
                try:
                    db_session.commit()
                except Exception:
                    db_session.rollback()
                    raise

            result.audit_log_path = self.l5.generate_audit_log_report(
                run.run_id, f"{output_dir}/audit_log_{output_prefix}.csv"
            )
            result.run = run
            self._write_json_log(run, bank_file_path, ledger_file_path, self.l4.escalations)
            return result

        run.total_bank_transactions = len(bank_transactions)
        run.total_ledger_transactions = len(ledger_transactions)

        # --- L3: Matching ---
        self.l5.log_action(run.run_id, "L3_MATCHING", "Running matching engine")
        match_results, grouped_results = self.l3.match_transactions(bank_transactions, ledger_transactions)

        for mr in match_results:
            if mr.tier.value == "TIER_1_EXACT":
                self.l5.log_action(
                    run.run_id, "L3_EXACT_MATCH",
                    f"Exact match: bank {mr.bank_transaction.transaction_id} <-> "
                    f"ledger {mr.ledger_transaction.transaction_id}",
                    transaction_id=mr.bank_transaction.transaction_id,
                )
                _audit_event(
                    AuditEventType.MATCH_CREATED,
                    target_entity_id=mr.bank_transaction.transaction_id,
                    target_entity_type="match",
                    payload={
                        "bank_transaction_id": mr.bank_transaction.transaction_id,
                        "ledger_transaction_id": mr.ledger_transaction.transaction_id if mr.ledger_transaction else None,
                        "tier": mr.tier.value,
                        "confidence": round(mr.confidence, 4),
                    },
                )
            elif mr.tier.value == "TIER_1B_TOLERANCE_MATCH":
                self.l5.log_action(
                    run.run_id, "L3_TOLERANCE_MATCH",
                    f"Tolerance match (confidence={mr.confidence:.4f}): "
                    f"bank {mr.bank_transaction.transaction_id} <-> "
                    f"ledger {mr.ledger_transaction.transaction_id}",
                    transaction_id=mr.bank_transaction.transaction_id,
                )
                _audit_event(
                    AuditEventType.MATCH_CREATED,
                    target_entity_id=mr.bank_transaction.transaction_id,
                    target_entity_type="match",
                    payload={
                        "bank_transaction_id": mr.bank_transaction.transaction_id,
                        "ledger_transaction_id": mr.ledger_transaction.transaction_id if mr.ledger_transaction else None,
                        "tier": mr.tier.value,
                        "confidence": round(mr.confidence, 4),
                    },
                )
            elif mr.tier.value == "TIER_2_FUZZY":
                self.l5.log_action(
                    run.run_id, "L3_FUZZY_MATCH",
                    f"Fuzzy match (confidence={mr.confidence:.2f}): "
                    f"bank {mr.bank_transaction.transaction_id} <-> "
                    f"ledger {mr.ledger_transaction.transaction_id}",
                    transaction_id=mr.bank_transaction.transaction_id,
                )
                _audit_event(
                    AuditEventType.FUZZY_MATCH_CREATED,
                    target_entity_id=mr.bank_transaction.transaction_id,
                    target_entity_type="match",
                    payload={
                        "bank_transaction_id": mr.bank_transaction.transaction_id,
                        "ledger_transaction_id": mr.ledger_transaction.transaction_id if mr.ledger_transaction else None,
                        "tier": mr.tier.value,
                        "confidence": round(mr.confidence, 4),
                    },
                )
            elif mr.tier.value == "TIER_3_NO_MATCH":
                _audit_event(
                    AuditEventType.NO_MATCH_DETECTED,
                    target_entity_id=mr.bank_transaction.transaction_id,
                    target_entity_type="match",
                    payload={
                        "bank_transaction_id": mr.bank_transaction.transaction_id,
                        "tier": mr.tier.value,
                    },
                )

        self._last_grouped_results = grouped_results  # for _write_json_log

        for gr in grouped_results:
            self.l5.log_action(
                run.run_id, f"L3_GROUPED_{gr.tier.name}",
                f"Grouped match ({gr.pattern.value}): {gr.grouping_rationale}",
                transaction_id=gr.group_id,
            )
            _audit_event(
                AuditEventType.MATCH_CREATED,
                target_entity_id=gr.group_id,
                target_entity_type="grouped_match",
                payload={
                    "group_id": gr.group_id,
                    "pattern": gr.pattern.value,
                    "tier": gr.tier.value,
                    "bank_total": gr.bank_total,
                    "ledger_total": gr.ledger_total,
                    "amount_delta": round(gr.amount_delta, 4),
                    "bank_transaction_count": len(gr.bank_transactions),
                    "ledger_transaction_count": len(gr.ledger_transactions),
                },
            )

        # --- L4: Decision & Patch ---
        self.l5.log_action(run.run_id, "L4_DECISION", "Processing decisions and patches")
        try:
            auto_fixes, escalations = self.l4.process_match_results(
                match_results,
                bank_transactions,
                ledger_transactions,
                total_bank_count=len(bank_transactions),
            )
            grouped_escalations = self.l4.process_grouped_results(grouped_results)
            escalations = escalations + grouped_escalations
        except AnomalyDetectedError as e:
            self.l5.log_action(run.run_id, "L4_ANOMALY",
                               f"Anomaly detected - run halted: {e}")
            run.status = "HALTED"
            run.completed_at = datetime.utcnow()
            result.error = f"Anomaly detected: {e}"
            result.escalation_count = len(self.l4.escalations)
            result.notification_text = self.l5.format_client_notification(self.l4.escalations)
            result.audit_log_path = self.l5.generate_audit_log_report(
                run.run_id, f"{output_dir}/audit_log_{output_prefix}.csv"
            )
            _audit_event(
                AuditEventType.ANOMALY_DETECTED,
                payload={"error": str(e), "escalation_count": len(self.l4.escalations)},
            )
            _audit_event(
                AuditEventType.RUN_HALTED,
                payload={"reason": "ANOMALY_DETECTED", "error": str(e)},
            )
            # Persist exception queue entries when a session is available
            if db_session is not None:
                result.exception_ids = self._persist_exceptions(
                    db_session, run.run_id, self.l4.escalations
                )
                for esc in self.l4.escalations:
                    _audit_event(
                        AuditEventType.ESCALATION_CREATED,
                        target_entity_id=esc.transaction_id,
                        target_entity_type="escalation",
                        payload={
                            "reason": esc.reason.value if hasattr(esc.reason, "value") else str(esc.reason),
                            "description": esc.description,
                            "amount": esc.amount,
                            "priority": esc.priority,
                        },
                    )
                if _run_record is not None:
                    _run_record.completed_at = run.completed_at
                    _run_record.status = "HALTED"
                    _run_record.escalated = len(self.l4.escalations)
                    db_session.flush()
                # Single commit: ANOMALY_DETECTED, RUN_HALTED, exception rows,
                # EXCEPTION_CREATED, and ESCALATION_CREATED events all atomic.
                try:
                    db_session.commit()
                except Exception:
                    db_session.rollback()
                    raise
            result.run = run
            self._write_json_log(run, bank_file_path, ledger_file_path, self.l4.escalations)
            return result

        # Log all auto-fixes (duplicates already handled inside L4)
        for fix in auto_fixes:
            self.l5.log_action(
                run.run_id, "L4_AUTO_FIX",
                f"Auto-fix applied: {fix.fix_type.value} - {fix.description}",
                transaction_id=fix.transaction_id,
            )
            _audit_event(
                AuditEventType.AUTO_FIX_APPLIED,
                target_entity_id=fix.transaction_id,
                target_entity_type="auto_fix",
                payload={
                    "fix_type": fix.fix_type.value,
                    "description": fix.description,
                    "original_value": fix.original_value,
                    "corrected_value": fix.corrected_value,
                },
            )

        for esc in escalations:
            self.l5.log_action(
                run.run_id, "L4_ESCALATION",
                f"Escalated: {esc.reason.value} - {esc.description}",
                transaction_id=esc.transaction_id,
            )
            _audit_event(
                AuditEventType.ESCALATION_CREATED,
                target_entity_id=esc.transaction_id,
                target_entity_type="escalation",
                payload={
                    "reason": esc.reason.value if hasattr(esc.reason, "value") else str(esc.reason),
                    "description": esc.description,
                    "amount": esc.amount,
                    "priority": esc.priority,
                },
            )

        # --- L5: Output ---
        matched_count = sum(1 for mr in match_results if mr.status == TransactionStatus.MATCHED)
        fuzzy_count = sum(1 for mr in match_results if mr.status == TransactionStatus.FUZZY_MATCH)

        run.matched = matched_count
        run.fuzzy_matched = fuzzy_count
        run.escalated = len(escalations)
        run.auto_fixed = len(auto_fixes)
        run.status = "COMPLETED"
        run.completed_at = datetime.utcnow()

        self.l5.log_action(run.run_id, "L5_OUTPUT", "Generating reconciliation report")
        result.report_path = self.l5.generate_reconciliation_report(
            run, match_results, auto_fixes, escalations,
            f"{output_dir}/recon_report_{output_prefix}.csv",
            grouped_results=grouped_results,
        )

        result.audit_log_path = self.l5.generate_audit_log_report(
            run.run_id, f"{output_dir}/audit_log_{output_prefix}.csv"
        )

        if escalations:
            result.notification_text = self.l5.format_client_notification(escalations)

        self.l5.log_action(run.run_id, "RUN_COMPLETED",
                           f"Run completed: {matched_count} matched, {fuzzy_count} fuzzy, "
                           f"{len(escalations)} escalated, {len(auto_fixes)} auto-fixed")

        _audit_event(
            AuditEventType.RUN_COMPLETED,
            payload={
                "matched": matched_count,
                "fuzzy_matched": fuzzy_count,
                "escalated": len(escalations),
                "auto_fixed": len(auto_fixes),
                "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            },
        )

        result.success = True
        result.match_count = matched_count
        result.escalation_count = len(escalations)
        result.auto_fix_count = len(auto_fixes)
        result.run = run

        # Persist exception queue entries and commit the entire run atomically.
        # _persist_exceptions() only flushes; this is the single commit point
        # for all writes made during the successful reconciliation path.
        if db_session is not None:
            result.exception_ids = self._persist_exceptions(
                db_session, run.run_id, escalations
            )
            if _run_record is not None:
                _run_record.completed_at = run.completed_at
                _run_record.status = "COMPLETED"
                _run_record.total_bank_transactions = run.total_bank_transactions
                _run_record.total_ledger_transactions = run.total_ledger_transactions
                _run_record.matched = run.matched
                _run_record.fuzzy_matched = run.fuzzy_matched
                _run_record.escalated = run.escalated
                _run_record.auto_fixed = run.auto_fixed
                db_session.flush()
            try:
                db_session.commit()
            except Exception:
                db_session.rollback()
                raise

        self._write_json_log(run, bank_file_path, ledger_file_path, escalations)

        return result

    def _persist_exceptions(
        self,
        db_session,
        run_id: str,
        escalations: List,
    ) -> List[str]:
        """
        Convert escalation objects into flushed (but not committed)
        ReconciliationExceptionRecord rows.

        Each call to ``create_exception`` flushes its row and its associated
        audit event into the current transaction.  The caller — always
        ``run_reconciliation`` — owns the final ``commit()`` / ``rollback()``
        so that all DB writes for a reconciliation run are committed atomically
        at a single, explicit boundary.

        Returns a list of newly created exception IDs.
        """
        from app.services.exception_workflow import create_exception as _ce
        ids: List[str] = []
        for esc in escalations:
            reason_val = esc.reason.value if hasattr(esc.reason, "value") else str(esc.reason)
            exc = _ce(
                db_session,
                run_id=run_id,
                transaction_id=esc.transaction_id,
                exception_reason=reason_val,
                description=esc.description,
                severity=esc.priority,
                amount=esc.amount,
            )
            ids.append(exc.id)
        # No commit here — transaction ownership belongs to run_reconciliation().
        return ids

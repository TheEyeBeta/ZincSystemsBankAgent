from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.payroll_processing.compliance import ComplianceReview
from app.agents.payroll_processing.models import ApprovalStatus, FindingSeverity, PayrollFinding


@dataclass(slots=True)
class PayrollDecision:
    approval_required: bool
    submission_ready: bool
    approval_status: ApprovalStatus
    auto_actions: list[str] = field(default_factory=list)
    escalations: list[PayrollFinding] = field(default_factory=list)
    notification_text: str = ""


class PayrollDecisionLayer:
    def decide(
        self,
        review: ComplianceReview,
        deduplicated_timesheet_rows: int = 0,
        excluded_timesheet_rows: int = 0,
    ) -> PayrollDecision:
        escalations = [finding for finding in review.findings if finding.severity == FindingSeverity.CRITICAL]
        warning_count = sum(1 for finding in review.findings if finding.severity == FindingSeverity.WARNING)

        auto_actions = [
            "Validated input files",
            "Calculated gross-to-net payroll",
            "Prepared draft payroll register",
        ]
        if deduplicated_timesheet_rows:
            auto_actions.append(f"Removed {deduplicated_timesheet_rows} duplicate timesheet row(s)")
        if excluded_timesheet_rows:
            auto_actions.append(f"Excluded {excluded_timesheet_rows} timesheet row(s) outside employment dates")

        submission_ready = len(escalations) == 0
        if submission_ready and warning_count == 0:
            approval_status = ApprovalStatus.READY_FOR_APPROVAL
            notification_text = "Draft payroll completed and is ready for approval."
        elif submission_ready:
            approval_status = ApprovalStatus.READY_FOR_APPROVAL
            notification_text = (
                "Draft payroll completed. It is ready for approval, but some items were adjusted before the draft was produced."
            )
        else:
            approval_status = ApprovalStatus.REVIEW_REQUIRED
            messages = "; ".join(f"{finding.employee_id}: {finding.message}" for finding in escalations)
            notification_text = (
                "Draft payroll completed, but approval is blocked until the following issues are reviewed: "
                + messages
            )

        return PayrollDecision(
            approval_required=True,
            submission_ready=submission_ready,
            approval_status=approval_status,
            auto_actions=auto_actions,
            escalations=escalations,
            notification_text=notification_text,
        )

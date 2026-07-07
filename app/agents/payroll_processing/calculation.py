from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.payroll_processing.models import (
    EmployeePayrollResult,
    FindingSeverity,
    PayrollBreakdown,
    PayrollFinding,
)
from app.agents.payroll_processing.normalisation import NormalisedPayrollBundle
from app.agents.payroll_processing.rules import DEFAULT_RULE_TABLE


@dataclass(slots=True)
class CalculatedPayrollBundle:
    employee_results: list[EmployeePayrollResult]
    findings: list[PayrollFinding] = field(default_factory=list)
    total_gross: float = 0.0
    total_net: float = 0.0


class PayrollCalculationLayer:
    def __init__(self, rule_table: dict | None = None) -> None:
        self.rule_table = rule_table or DEFAULT_RULE_TABLE

    def calculate(self, bundle: NormalisedPayrollBundle) -> CalculatedPayrollBundle:
        findings = list(bundle.findings)
        employee_results: list[EmployeePayrollResult] = []
        total_gross = 0.0
        total_net = 0.0

        for workload in bundle.workloads:
            employee = workload.employee
            rule = self.rule_table[employee.jurisdiction]

            total_regular_hours = sum(entry.regular_hours for entry in workload.timesheets)
            total_overtime_hours = sum(entry.overtime_hours for entry in workload.timesheets)
            total_sick_leave_hours = sum(entry.sick_leave_hours for entry in workload.timesheets)
            total_unpaid_leave_hours = sum(entry.unpaid_leave_hours for entry in workload.timesheets)
            total_bonus = sum(entry.bonus for entry in workload.timesheets)

            regular_pay = round(total_regular_hours * employee.hourly_rate, 2)
            overtime_pay = round(total_overtime_hours * employee.hourly_rate * rule.overtime_multiplier, 2)
            sick_pay = round(total_sick_leave_hours * employee.hourly_rate * rule.sick_pay_factor, 2)
            bonus_pay = round(total_bonus, 2)
            unpaid_leave_deduction = round(total_unpaid_leave_hours * employee.hourly_rate, 2)

            gross_pay = round(regular_pay + overtime_pay + sick_pay + bonus_pay, 2)
            income_tax = round(gross_pay * rule.income_tax_rate, 2)
            social_charge = round(
                gross_pay * (rule.social_charge_rate + rule.national_insurance_rate),
                2,
            )
            net_pay = round(gross_pay - unpaid_leave_deduction - income_tax - social_charge, 2)

            if net_pay < 0:
                findings.append(
                    PayrollFinding(
                        employee_id=employee.employee_id,
                        code="NEGATIVE_NET_PAY",
                        severity=FindingSeverity.CRITICAL,
                        message="The calculated net pay is negative and must be reviewed before payroll can be released.",
                        details=f"net_pay={net_pay:.2f}",
                    )
                )

            total_gross += gross_pay
            total_net += net_pay

            employee_results.append(
                EmployeePayrollResult(
                    employee=employee,
                    breakdown=PayrollBreakdown(
                        regular_pay=regular_pay,
                        overtime_pay=overtime_pay,
                        sick_pay=sick_pay,
                        bonus_pay=bonus_pay,
                        unpaid_leave_deduction=unpaid_leave_deduction,
                        income_tax=income_tax,
                        social_charge=social_charge,
                        net_pay=net_pay,
                    ),
                    total_regular_hours=round(total_regular_hours, 2),
                    total_overtime_hours=round(total_overtime_hours, 2),
                    total_sick_leave_hours=round(total_sick_leave_hours, 2),
                    total_unpaid_leave_hours=round(total_unpaid_leave_hours, 2),
                    total_bonus=round(total_bonus, 2),
                )
            )

        return CalculatedPayrollBundle(
            employee_results=employee_results,
            findings=findings,
            total_gross=round(total_gross, 2),
            total_net=round(total_net, 2),
        )

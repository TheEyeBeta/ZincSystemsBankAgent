from __future__ import annotations

from dataclasses import dataclass

from app.agents.payroll_processing.models import Jurisdiction


@dataclass(frozen=True, slots=True)
class JurisdictionRuleSet:
    jurisdiction: Jurisdiction
    valid_tax_codes: tuple[str, ...]
    income_tax_rate: float
    social_charge_rate: float = 0.0
    national_insurance_rate: float = 0.0
    overtime_multiplier: float = 1.5
    sick_pay_factor: float = 0.5


DEFAULT_RULE_TABLE: dict[Jurisdiction, JurisdictionRuleSet] = {
    Jurisdiction.IRELAND: JurisdictionRuleSet(
        jurisdiction=Jurisdiction.IRELAND,
        valid_tax_codes=("IE_STD", "IE_EMERG"),
        income_tax_rate=0.20,
        social_charge_rate=0.04,
        national_insurance_rate=0.0,
        overtime_multiplier=1.5,
        sick_pay_factor=0.5,
    ),
    Jurisdiction.UK: JurisdictionRuleSet(
        jurisdiction=Jurisdiction.UK,
        valid_tax_codes=("UK_STD", "UK_BR"),
        income_tax_rate=0.20,
        social_charge_rate=0.0,
        national_insurance_rate=0.08,
        overtime_multiplier=1.5,
        sick_pay_factor=0.5,
    ),
}

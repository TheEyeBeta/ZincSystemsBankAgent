from app.agents.models import AgentDescriptor, AgentLayerDefinition


DESCRIPTOR = AgentDescriptor(
    agent_id="payroll_processing",
    agent_number=4,
    slug="payroll-processing",
    name="Payroll Processing and PAYE Compliance",
    status="COMPLETE",
    implementation_state="implemented",
    summary=(
        "Prepares draft payroll runs, validates compliance controls, and "
        "produces approval packs without executing payments."
    ),
    architecture_document="Agent_4_Payroll_Architecture.docx",
    scope_boundaries=(
        "Will not make autonomous payments.",
        "Will not submit filings to Revenue or HMRC autonomously.",
        "Will not change contracts or tax codes without approval.",
        "Will not fabricate missing payroll data or adjudicate legal edge cases.",
    ),
    layers=(
        AgentLayerDefinition("timesheet_ingestion", "Timesheet Ingestion", "Collect hours, overtime, bonuses, and leave data."),
        AgentLayerDefinition("employee_normalisation", "Employee Data Normalisation", "Build canonical employee records and jurisdiction routing."),
        AgentLayerDefinition("calculation", "Calculation Engine", "Compute gross-to-net payroll for Ireland and the UK."),
        AgentLayerDefinition("compliance", "Compliance Check", "Validate payroll runs against rules and anomaly checks."),
        AgentLayerDefinition("decision", "Decision and Patch", "Suggest corrections and escalate anything requiring approval."),
        AgentLayerDefinition("output", "Output", "Generate payroll registers, payslip previews, compliance reports, and approval packs."),
    ),
    outputs=(
        "Payroll register",
        "Payslip preview",
        "Compliance report",
        "Approval pack",
    ),
    planned_phases=(
        "Define domain models.",
        "Build ingestion pipelines.",
        "Create employee normalisation layer.",
        "Implement calculation engine and compliance rules.",
        "Build decision flow and approval UI.",
    ),
)

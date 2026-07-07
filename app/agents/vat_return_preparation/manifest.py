from app.agents.models import AgentDescriptor, AgentLayerDefinition


DESCRIPTOR = AgentDescriptor(
    agent_id="vat_return_preparation",
    agent_number=3,
    slug="vat-return-preparation",
    name="VAT Return Preparation",
    status="COMPLETE",
    implementation_state="implemented",
    summary=(
        "Builds draft VAT returns from accounting data, reconciles categories, "
        "and produces exception and audit reports for review."
    ),
    architecture_document="Agent_3_VAT_Return_Preparation.docx",
    scope_boundaries=(
        "Will not submit VAT returns autonomously.",
        "Will not fabricate missing data.",
        "Will not alter accounting records without approval.",
        "Will not make ambiguous legal tax decisions.",
    ),
    layers=(
        AgentLayerDefinition("ingestion", "Ingestion", "Pull raw accounting data and store it immutably."),
        AgentLayerDefinition("normalisation", "Normalisation", "Convert source data into a canonical VAT ledger."),
        AgentLayerDefinition("calculation", "Calculation", "Aggregate VAT by category into draft return values."),
        AgentLayerDefinition("decision", "Decision and Patch", "Flag low-confidence items and propose corrections."),
        AgentLayerDefinition("output", "Output", "Generate draft returns, exceptions, reconciliations, and audit logs."),
    ),
    outputs=(
        "Draft VAT return",
        "Exception report",
        "Reconciliation report",
        "Audit log",
    ),
    planned_phases=(
        "Define data model.",
        "Build ingestion pipeline.",
        "Implement normalisation.",
        "Build VAT rules engine and calculation engine.",
        "Add exception handling and reviewer workflow.",
    ),
)

from app.agents.models import AgentDescriptor, AgentLayerDefinition


DESCRIPTOR = AgentDescriptor(
    agent_id="bank_reconciliation",
    agent_number=1,
    slug="bank-reconciliation",
    name="Bank Reconciliation",
    status="COMPLETE",
    implementation_state="implemented",
    summary=(
        "Matches bank statements to internal ledgers, applies bounded fixes, "
        "and produces reports, audit logs, and client notifications."
    ),
    architecture_document="ZincSystems_BankReconciliation_Architecture_v1.docx",
    scope_boundaries=(
        "Will not file tax returns or submit to regulators.",
        "Will not initiate payments or modify external bank systems.",
        "Will not change client ledgers outside permitted sandbox fixes.",
        "Escalates any issue outside its explicit auto-fix rules.",
    ),
    layers=(
        AgentLayerDefinition("l1", "Ingestion", "Validate and ingest bank statements and ledgers."),
        AgentLayerDefinition("l2", "Normalisation", "Convert source files into canonical transactions."),
        AgentLayerDefinition("l3", "Matching", "Run exact, fuzzy, and fallback transaction matching."),
        AgentLayerDefinition("l4", "Decision", "Apply bounded fixes and escalate exceptions."),
        AgentLayerDefinition("l5", "Output", "Generate reports, audit logs, and client notifications."),
    ),
    outputs=(
        "Reconciliation report",
        "Audit log",
        "JSON run log",
        "Client notification",
    ),
    legacy_endpoints=("/reconcile", "/reconcile/files", "/logs"),
)

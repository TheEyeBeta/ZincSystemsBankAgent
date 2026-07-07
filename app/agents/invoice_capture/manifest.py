from app.agents.models import AgentDescriptor, AgentLayerDefinition


DESCRIPTOR = AgentDescriptor(
    agent_id="invoice_capture",
    agent_number=2,
    slug="invoice-capture",
    name="Supplier Invoice Capture and Data Entry",
    status="COMPLETE",
    implementation_state="implemented",
    summary=(
        "Captures supplier invoices, extracts fields, validates them against "
        "policy, and prepares accounting entry drafts."
    ),
    architecture_document="Agent_2_Invoice_Capture_Architecture.docx",
    scope_boundaries=(
        "Will not execute or approve payments.",
        "Will not create or edit suppliers by default.",
        "Will not post journal entries outside invoice workflows.",
        "Will not guess missing financial data or ambiguous VAT treatment.",
    ),
    layers=(
        AgentLayerDefinition("ingestion", "Ingestion", "Intake files from email, upload, or storage and create jobs."),
        AgentLayerDefinition("normalisation", "Normalisation", "Run OCR and build a canonical invoice object."),
        AgentLayerDefinition("matching", "Matching", "Match supplier, duplicate, PO, and tax context."),
        AgentLayerDefinition("decision", "Decision and Patch", "Apply rule-based policies for draft, post, escalate, or reject."),
        AgentLayerDefinition("output", "Output", "Push drafts, audit logs, and exception notifications."),
    ),
    outputs=(
        "Draft or posted invoice record",
        "Audit log",
        "Exception notification",
        "JSON run log",
    ),
    legacy_endpoints=("/api/agents/invoice-capture/run", "/api/agents/invoice-capture/run/files"),
)

# Zinc Systems

**AI-powered SME automation platform built for Ireland and the UK.**

Zinc Systems replaces repetitive operational tasks with autonomous agents that operate within strict permission boundaries, self-heal within defined limits, and escalate everything else to the business owner in plain English.

This is not a dashboard. This is not a reporting tool. Each agent does the actual work — matching transactions, reading invoices, calculating VAT, processing payroll — and only stops when it hits something it cannot safely resolve alone.

---

## Design Philosophy

- **Narrow by design.** Every agent does one thing exceptionally well. No agent tries to do everything.
- **Stable over flashy.** Reliability matters more than features. A boring agent that never breaks is worth more than a clever one that fails under pressure.
- **No agent exceeds its permission boundary.** Development agents can auto-fix rounding differences. Production agents escalate everything to a human. No exceptions.
- **No agent touches production without human approval.** Every deployment, every auto-fix in production, every client-facing output goes through a human gate.
- **Built for non-technical SME owners.** No IT department. No developer on staff. Every notification, every escalation, every report is written in plain English that a business owner can act on without technical knowledge.

---

## Repo Structure

```
zinc-systems/
├── app/                          # Core application
│   ├── main.py                   # FastAPI application and API endpoints
│   ├── config.py                 # Environment settings and matching thresholds
│   ├── static/                   # Frontend UI (HTML/JS served by FastAPI)
│   ├── layers/                   # 5-layer reconciliation pipeline
│   │   ├── l1_ingestion.py       # L1: File ingestion and validation
│   │   ├── l2_normalisation.py   # L2: Data normalisation and duplicate detection
│   │   ├── l3_matching.py        # L3: Exact and fuzzy transaction matching
│   │   ├── l4_decision.py        # L4: Decision engine, auto-fix, fraud detection
│   │   └── l5_output.py          # L5: Report generation, audit logging, notifications
│   ├── services/                 # Business logic services
│   │   ├── reconciliation_engine.py  # Orchestrates L1-L5 pipeline
│   │   └── llm_matcher.py           # LLM-based semantic matching fallback
│   ├── schemas/                  # Data models (Transaction, Escalation, etc.)
│   ├── models/                   # Database models
│   └── api/                      # API module
├── tests/                        # Test suite
│   ├── test_reconciliation.py    # 34 unit and integration tests
│   └── test_data/                # 20 structured test CSVs (10 bank + 10 ledger)
├── TestCSV/                      # 56-file production test suite
│   ├── FILE_01.csv … FILE_56.csv     # Bank statement test files
│   └── LEDGER_01.csv … LEDGER_56.csv # Matching ledger files
├── brennan_sons_generated_data_bundle/  # Real-format client data bundle
├── logs/                         # JSON log files — one per reconciliation run
├── output/                       # Reconciliation reports and audit logs
├── alembic/                      # Database migration scripts
├── run_local.py                  # Local test runner (Brennan suite + TestCSV smoke)
├── generate_test_ledgers.py      # Generates matching ledgers for TestCSV files
├── requirements.txt              # Python dependencies
├── .env                          # Environment variables (not committed)
├── .env.example                  # Template for environment variables
└── README.md                     # This file
```

---

## Agents Overview

| Agent | Name | Status | Evidence |
|-------|------|--------|----------|
| **Agent 1** | Bank Reconciliation | **COMPLETE** | 56 files, 111,514 transactions, 34 unit tests, zero crashes |
| **Agent 2** | Invoice Capture | IN PROGRESS | — |
| **Agent 3** | VAT Return Preparation | IN PROGRESS | — |
| **Agent 4** | Payroll Processing | IN PROGRESS | — |

### Agent 1 — Bank Reconciliation

Takes a bank statement CSV and an internal ledger CSV, runs them through a 5-layer pipeline, and produces a reconciliation report, an audit log, and a JSON run log.

**What it does:**
- Ingests bank statements and ledgers in multiple formats (CSV, XLSX)
- Normalises dates, amounts, descriptions, and currency formats
- Matches transactions using exact match (Tier 1) and fuzzy match (Tier 2)
- Auto-fixes rounding differences within 0.02 tolerance (development/staging only)
- Detects and removes duplicate ledger entries
- Flags suspicious transactions: round amounts over 5,000, same-day duplicate payments
- Halts the entire run if more than 50% of transactions are unmatched (anomaly gate)
- Generates plain-English client notifications explaining what needs attention
- Writes a full audit trail of every action taken during the run

**Proven performance:**
- 56-file test suite covering 5 categories of test data
- 111,514 total transactions processed across all test runs
- 108,807 matched, 533 fuzzy matched, 2,669 escalated, 1,560 auto-fixed
- Zero crashes, zero data loss, zero false negatives on clean data
- Full batch run completes in 3 minutes 12 seconds

---

## Permission Architecture

The system operates under three environment levels. The environment is set via the `ENVIRONMENT` variable in `.env`.

### Development

- Auto-fix rounding differences within tolerance: **YES**
- Auto-remove duplicate ledger entries: **YES**
- Direct file path API access: **YES**
- All escalations logged but no external notifications sent

### Staging

- Auto-fix rounding differences within tolerance: **YES**
- Auto-remove duplicate ledger entries: **YES**
- Direct file path API access: **NO**
- Notifications generated but sent to test channels only

### Production

- Auto-fix rounding differences: **NO** — escalated to human
- Auto-remove duplicates: **NO** — escalated to human
- Direct file path API access: **NO**
- All escalations sent to the business owner via email/SMS
- No agent action modifies data without human approval

**Why this matters:** An SME owner with no IT department needs to trust that the system will never silently change their financial records. In production, the agent identifies problems and tells the human. The human decides what to fix.

---

## Output and Logging Standard

Every reconciliation run produces three output files:

### 1. JSON Log — `logs/{bank_filename}_{YYYYMMDD_HHMMSS}.json`

Machine-readable run summary. Used for the history dashboard and evidence trail.

Contains:
- `run_id` — unique identifier for this run
- `bank_statement_file` — filename of the bank statement processed
- `ledger_file` — filename of the ledger processed
- `started_at` / `completed_at` — ISO 8601 timestamps
- `duration_seconds` — total processing time
- `total_bank_transactions` / `total_ledger_transactions` — input counts
- `matched` / `fuzzy_matched` / `auto_fixed` / `escalated` — result counts
- `status` — `COMPLETED`, `HALTED`, or `FAILED`
- `escalations[]` — every escalation with transaction ID, reason, description, amount, and priority

### 2. Reconciliation Report — `output/recon_report_{bank_filename}_{YYYYMMDD_HHMMSS}.csv`

Client-facing report with sections:
- Summary (run ID, status, counts)
- Matched Transactions (bank ID, date, description, amount, ledger ID, match tier, confidence)
- Flagged Discrepancies (auto-fixes applied with original and corrected values)
- Escalated Items (transaction ID, reason, description, amount, priority)
- Balance Summary (totals and difference analysis)

### 3. Audit Log — `output/audit_log_{bank_filename}_{YYYYMMDD_HHMMSS}.csv`

Internal trace of every action the engine took during the run. Every L1 ingestion step, every L3 match decision, every L4 escalation — timestamped and linked to the run ID.

Columns: Timestamp, Run ID, Action, Transaction ID, Details

**Naming convention:** All three files use `{bank_filename}_{YYYYMMDD_HHMMSS}` format. Never overwrites — a counter suffix is appended if a file already exists for that second.

---

## Test Data Standard

All test data follows a 5-category structure. Any new agent must be tested against all 5 categories before it is considered complete.

### Category 1 — Clean Data (Files 01–10)

**Purpose:** Baseline. Perfect data with no errors.

**What it proves:** The agent produces a clean 100% matched report when everything is correct. If it fails here, nothing else matters.

**Expected result:** 100% match rate, zero escalations, zero false positives.

### Category 2 — Deliberate Errors (Files 11–20)

**Purpose:** Accuracy. Real-world bookkeeping mistakes buried in normal data.

**What it proves:** The agent catches what a tired human would miss. Unmatched transactions, rounding differences, duplicates, wrong dates.

**Expected result:** Escalations for removed/unmatched entries, auto-fixes for rounding, detection of duplicates and date mismatches.

### Category 3 — Stress and Edge Cases (Files 21–30)

**Purpose:** Resilience. Broken and weird data that real SME software exports produce.

**What it proves:** The agent handles gracefully without crashing. Special characters, missing fields, wrong currency prefixes, unusual date formats, mangled descriptions.

**Expected result:** Some rows dropped during preprocessing, fuzzy matching engages on mangled descriptions, zero crashes.

### Category 4 — Anomaly and Fraud Detection (Files 31–40)

**Purpose:** Security. Suspicious transactions hidden inside normal data.

**What it proves:** The fraud detection layer fires correctly. Large round numbers over the threshold, duplicate same-day payments, entries from unverified sources.

**Expected result:** Suspicious transactions flagged with high priority escalations. Fraud-specific section in client notification.

### Category 5 — Mixed Everything (Files 41–56)

**Purpose:** Production simulation. All error types combined unpredictably.

**What it proves:** The agent handles real-world data where all issue types appear together. This is what a real client's data actually looks like.

**Expected result:** Mix of escalations, fuzzy matches, auto-fixes, and clean matches. If the agent passes all files in this category cleanly, it is ready for a real business.

---

## Tech Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| **Backend** | Python 3.10+ | Core application language |
| **API Framework** | FastAPI | REST API with file upload, auto-documentation |
| **Database** | Supabase (PostgreSQL) | Client data, run history, user management |
| **Hosting** | Railway | Deployment and scaling |
| **AI** | OpenAI GPT-4o via API | Semantic matching fallback in L3 |
| **Data Processing** | Pandas | CSV/XLSX ingestion and manipulation |
| **Fuzzy Matching** | thefuzz + python-Levenshtein | Description similarity scoring |
| **Frontend** | HTML/JS (static, served by FastAPI) | Upload UI and run history dashboard |
| **Notifications** | SendGrid (email) + Twilio (SMS) | Client escalation delivery |

---

## How To Add A New Agent

Follow this process exactly. Do not skip steps.

### Step 1 — Define the scope

Write a one-paragraph description of what the agent does. It must do one thing. If the description contains the word "and" more than once, the scope is too broad. Split it.

### Step 2 — Design the layer architecture

Every agent follows the 5-layer pattern:
- **L1 Ingestion** — Read and validate input files
- **L2 Normalisation** — Convert to internal data format
- **L3 Processing** — Core business logic (matching, calculation, extraction)
- **L4 Decision** — Determine what can be auto-handled vs. what needs human review
- **L5 Output** — Generate reports, audit logs, and client notifications

Build each layer in isolation. Each layer receives input from the previous layer and passes output to the next. No layer reaches across the stack.

### Step 3 — Build the layers

Implement L1 through L5 in order. Write unit tests for each layer before moving to the next. Each layer must handle errors gracefully and never crash.

### Step 4 — Wire the engine

Create a service class (like `ReconciliationEngine`) that orchestrates L1 through L5 in sequence. Include comprehensive error handling at each layer with escalation fallback.

### Step 5 — Generate test data

Create test files across all 5 categories: clean, deliberate errors, stress, anomaly, and mixed. Minimum 50 test files.

### Step 6 — Run the full test suite

Run the agent against all test files. Document results. Every file must complete without crashing. The agent must pass all 5 test categories before it is considered ready.

### Step 7 — Add JSON logging

Every run must write a JSON log to `logs/` using the `{filename}_{YYYYMMDD_HHMMSS}.json` naming convention. The log must contain all fields defined in the Output and Logging Standard section above.

### Step 8 — Add API endpoint

Add a POST endpoint to `app/main.py` that accepts file uploads and returns the result as JSON. Follow the pattern established by `/reconcile`.

### Step 9 — Add to this README

Update the Agents Overview table. Document the agent's purpose, what it does, and its test results.

---

## Rules For Any AI Agent Working In This Repo

1. **Read this README first.** Understand the architecture before touching any code.

2. **Never modify shared infrastructure without checking dependencies across all agents.** Changes to `app/config.py`, `app/main.py`, or `app/schemas/` affect every agent. Verify nothing breaks.

3. **Never skip the test data pipeline.** Every code change must be validated against the test suite. Run `python -m pytest tests/test_reconciliation.py` before considering any change complete.

4. **Never deploy to Railway without passing all 5 test categories.** Clean, errors, stress, anomaly, and mixed. All must pass. No exceptions.

5. **Always write to logs/.** Every agent run must produce a JSON log file. This is the evidence trail. No log, no proof.

6. **Always follow the permission architecture.** Check the `ENVIRONMENT` setting before applying any auto-fix. Development and staging may auto-fix within tolerance. Production escalates everything.

7. **Never overwrite existing output files.** Every run gets its own uniquely named files. Append a counter suffix if a filename collision occurs.

8. **Keep notifications in plain English.** Every client-facing message must be understandable by a business owner with no technical background. No jargon. No transaction IDs in client notifications. Say what happened and what they need to do.

9. **Handle errors gracefully.** No agent should ever crash on bad input. Ingest what you can, skip what you cannot, escalate what is suspicious, and always produce an audit log — even on failure.

10. **One agent, one job.** Do not add features that belong in a different agent. If you find yourself building something that does not directly serve the agent's single purpose, stop and create a new agent instead.

---

*Zinc Systems Ltd. — Built in Dublin, for businesses that cannot afford to get their numbers wrong.*

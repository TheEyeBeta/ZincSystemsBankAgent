# MASTER TEST REPORT

Report basis:
- Metrics use the latest JSON log per `FILE_XX` in each `logs/agent_XX/` directory when duplicate reruns exist.
- Auxiliary JSON files without the expected `FILE_XX` naming were excluded from file-pair counts.
- `N/A` means the metric is not present in that agent's JSON log schema.

## Agent 1 - Bank Reconciliation

Files run: 1

Category status:
- Clean: FAIL (1/10 latest file logs present)
- Errors: FAIL (0/10 latest file logs present)
- Stress: FAIL (0/10 latest file logs present)
- Fraud: FAIL (0/10 latest file logs present)
- Mixed: FAIL (0/16 latest file logs present)

Totals:
- Matched: 2000
- Fuzzy matched: 0
- Escalated: 0
- Auto fixed: 0
- Total duration: 1.37s

Failure details:
- Duplicate earlier attempt exists for `FILE_01`: `recon_FILE_01_20260331_025245.json` recorded `status=FAILED` with escalation reason `INGESTION_FAILURE` and description `The bank statement file is missing required column(s): amount, date. Found columns: balance, credit, debit, description, transaction_date`.

Overall status: NEEDS ATTENTION

## Agent 2 - Invoice Capture

Files run: 21

Category status:
- Clean: PASS (10/10 latest file logs present)
- Errors: PASS (10/10 latest file logs present)
- Stress: FAIL (1/10 latest file logs present; `FILE_21` logged `status=FAILED`)
- Fraud: FAIL (0/10 latest file logs present)
- Mixed: FAIL (0/10 latest file logs present)

Totals:
- Matched: N/A
- Fuzzy matched: N/A
- Escalated: 40000
- Auto fixed: 0
- Total duration: 16.19s

Failure details:
- `invoice_FILE_21_20260331_034109.json` recorded `status=FAILED`.
- No error field is present in the Agent 2 JSON log schema for the failing run.

Overall status: NEEDS ATTENTION

## Agent 3 - VAT Return

Files run: 11

Category status:
- Clean: PASS (10/10 latest file logs present)
- Errors: FAIL (1/10 latest file logs present; `FILE_11` logged `status=FAILED`)
- Stress: FAIL (0/10 latest file logs present)
- Fraud: FAIL (0/10 latest file logs present)
- Mixed: FAIL (0/10 latest file logs present)

Totals:
- Matched: N/A
- Fuzzy matched: N/A
- Escalated: N/A
- Auto fixed: N/A
- Total duration: 3.326s

Failure details:
- `vat_FILE_11_20260331_034805.json` recorded `status=FAILED`.
- The failing JSON log contains finding message `Cannot infer VAT category from rate 0.14`.
- Auxiliary JSON excluded from file-pair counts: `vat_return_VAT_FILE_01_20260331_032215.json`.

Overall status: NEEDS ATTENTION

## Agent 4 - Payroll

Files run: 11

Category status:
- Clean: PASS (10/10 latest file logs present)
- Errors: FAIL (1/10 latest file logs present; `FILE_11` logged `status=FAILED`)
- Stress: FAIL (0/10 latest file logs present)
- Fraud: FAIL (0/10 latest file logs present)
- Mixed: FAIL (0/10 latest file logs present)

Totals:
- Matched: N/A
- Fuzzy matched: N/A
- Escalated: N/A
- Auto fixed: N/A
- Total duration: 5.115s

Failure details:
- `payroll_FILE_11_20260331_035255.json` recorded `status=FAILED`.
- No error field is present in the Agent 4 JSON log schema for the failing run.
- Auxiliary JSON excluded from file-pair counts: `payroll_20260331_033014.json`.

Overall status: NEEDS ATTENTION

export interface RunSummary {
  matched: number
  fuzzy_matched: number
  escalated: number
  auto_fixed: number
  total_bank_transactions: number
  total_ledger_transactions: number
}

export interface RunResult {
  run_id: string
  status: 'COMPLETED' | 'HALTED' | 'FAILED' | string
  started_at: string
  completed_at?: string
  summary: RunSummary
  error?: string
  client_notification?: string
}

export interface Exception {
  exception_id: string
  transaction_id: string
  reason: string
  severity: string
  status: string
  amount?: number
}

export interface ActionPayload {
  actor_id: string
  actor_display_name: string
  actor_role: string
  reason: string
}

export interface AuditVerifyResult {
  chain_valid: boolean
  run_id: string
  event_count?: number
}

export interface AuditEvent {
  event_id: string
  event_type: string
  timestamp: string
  payload: Record<string, unknown>
}

import { useState, useEffect } from 'react'
import type { AuditVerifyResult, AuditEvent } from '../types'

interface Props {
  initialRunId?: string
}

export function AuditChain({ initialRunId = '' }: Props) {
  const [runId, setRunId]             = useState(initialRunId)
  const [verifying, setVerifying]     = useState(false)
  const [verifyResult, setVerifyResult] = useState<AuditVerifyResult | null>(null)
  const [events, setEvents]           = useState<AuditEvent[] | null>(null)
  const [error, setError]             = useState<string | null>(null)
  const [expanded, setExpanded]       = useState<Set<string>>(new Set())

  // Sync when parent pushes a run_id (e.g. from "View Audit Chain" button)
  useEffect(() => {
    if (initialRunId) setRunId(initialRunId)
  }, [initialRunId])

  async function handleVerify() {
    const id = runId.trim()
    if (!id) return
    setVerifying(true)
    setError(null)
    setVerifyResult(null)
    setEvents(null)
    setExpanded(new Set())

    try {
      const [verifyResp, eventsResp] = await Promise.all([
        fetch(`/api/agents/bank-reconciliation/runs/${encodeURIComponent(id)}/events/verify`),
        fetch(`/api/agents/bank-reconciliation/runs/${encodeURIComponent(id)}/events`),
      ])

      if (!verifyResp.ok) {
        let detail = `HTTP ${verifyResp.status}`
        try {
          const body = await verifyResp.json()
          if (body.detail) detail = `HTTP ${verifyResp.status} — ${body.detail}`
        } catch { /* non-JSON */ }
        setError(detail)
        return
      }

      const vData = await verifyResp.json() as AuditVerifyResult
      setVerifyResult(vData)

      if (eventsResp.ok) {
        const eData = await eventsResp.json() as unknown
        if (Array.isArray(eData)) {
          setEvents(eData as AuditEvent[])
        } else if (eData && typeof eData === 'object' && 'events' in eData) {
          setEvents((eData as { events: AuditEvent[] }).events ?? [])
        } else {
          setEvents([])
        }
      }
    } catch (err) {
      setError(String(err))
    } finally {
      setVerifying(false)
    }
  }

  function toggleExpand(id: string) {
    setExpanded(prev => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  }

  return (
    <div className="space-y-6">
      {/* Input */}
      <div className="bg-slate-800 border border-slate-700 rounded-xl p-6">
        <h2 className="text-sm font-semibold text-white uppercase tracking-wider mb-4">Verify Audit Chain</h2>
        <div className="flex gap-3">
          <input
            type="text"
            value={runId}
            onChange={e => setRunId(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter') void handleVerify() }}
            placeholder="Run ID (UUID)"
            className="flex-1 min-w-0 bg-slate-900 border border-slate-600 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 font-mono focus:outline-none focus:ring-1 focus:ring-blue-500"
          />
          <button
            onClick={() => void handleVerify()}
            disabled={!runId.trim() || verifying}
            className="px-5 py-2 bg-blue-600 hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed text-white font-semibold rounded-lg text-sm transition-colors whitespace-nowrap"
          >
            {verifying ? 'Checking…' : 'Verify'}
          </button>
        </div>
      </div>

      {/* Error */}
      {error && (
        <div className="bg-red-500/10 border-l-4 border-red-500 rounded-r-xl p-4">
          <p className="text-sm text-red-300">{error}</p>
        </div>
      )}

      {/* Verify result badge */}
      {verifyResult && (
        <div className={`rounded-xl p-6 border ${
          verifyResult.chain_valid
            ? 'bg-green-500/10 border-green-500/30'
            : 'bg-red-500/10 border-red-500/30'
        }`}>
          <div className={`text-5xl font-black tracking-tight ${
            verifyResult.chain_valid ? 'text-green-400' : 'text-red-400'
          }`}>
            {verifyResult.chain_valid ? '✓ VALID' : '✗ INVALID'}
          </div>
          <p className={`text-sm mt-3 leading-relaxed ${
            verifyResult.chain_valid ? 'text-green-300' : 'text-red-300'
          }`}>
            {verifyResult.chain_valid
              ? 'All audit event hashes are intact. The chain has not been tampered with.'
              : 'Audit chain integrity check failed. One or more event hashes do not match.'}
          </p>
          {verifyResult.event_count != null && (
            <p className="text-xs text-slate-400 mt-2 tabular-nums">
              {verifyResult.event_count} event{verifyResult.event_count !== 1 ? 's' : ''} verified
            </p>
          )}
        </div>
      )}

      {/* Event timeline */}
      {events && events.length > 0 && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-6">
          <h3 className="text-sm font-semibold text-white uppercase tracking-wider mb-5">
            Audit Timeline
            <span className="ml-2 text-slate-400 font-normal normal-case">
              ({events.length} event{events.length !== 1 ? 's' : ''})
            </span>
          </h3>

          <div className="relative">
            {/* Vertical line */}
            <div className="absolute left-3 top-3 bottom-3 w-px bg-slate-700" aria-hidden />

            <div className="space-y-4">
              {events.map(ev => {
                const isOpen = expanded.has(ev.event_id)
                return (
                  <div key={ev.event_id} className="relative pl-10">
                    {/* Dot */}
                    <div className="absolute left-0 top-2 w-6 h-6 rounded-full bg-slate-800 border-2 border-slate-600 flex items-center justify-center">
                      <div className="w-2 h-2 rounded-full bg-blue-400" />
                    </div>

                    <div className="bg-slate-900 border border-slate-700/50 rounded-lg p-3.5">
                      <div className="flex items-start justify-between gap-3 flex-wrap">
                        <span className="text-xs font-semibold font-mono text-blue-300">
                          {ev.event_type}
                        </span>
                        <span className="text-xs text-slate-400 tabular-nums shrink-0">
                          {new Date(ev.timestamp).toLocaleString()}
                        </span>
                      </div>

                      <button
                        onClick={() => toggleExpand(ev.event_id)}
                        className="mt-2 text-xs text-slate-500 hover:text-slate-300 transition-colors"
                      >
                        {isOpen ? '▲ Hide payload' : '▼ Show payload'}
                      </button>

                      {isOpen && (
                        <pre className="mt-2 text-xs text-slate-300 bg-black/30 border border-slate-700/50 rounded-md p-3 overflow-x-auto leading-relaxed">
                          {JSON.stringify(ev.payload, null, 2)}
                        </pre>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        </div>
      )}

      {events && events.length === 0 && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-10 text-center text-slate-400 text-sm">
          No events found for this run.
        </div>
      )}
    </div>
  )
}

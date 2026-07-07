import { useState, useEffect, useCallback } from 'react'
import type { Exception, ActionPayload } from '../types'
import { Badge } from '../components/Badge'
import { Modal } from '../components/Modal'

type Action = 'approve' | 'reject' | 'override'

interface PendingAction {
  exceptionId: string
  action: Action
}

const ACTION_LABELS: Record<Action, string> = {
  approve:  'Approve Exception',
  reject:   'Reject Exception',
  override: 'Override Exception',
}

const ACTION_STYLES: Record<Action, string> = {
  approve:  'bg-green-600/15 text-green-400 hover:bg-green-600/30 border border-green-600/20',
  reject:   'bg-red-600/15   text-red-400   hover:bg-red-600/30   border border-red-600/20',
  override: 'bg-blue-600/15  text-blue-400  hover:bg-blue-600/30  border border-blue-600/20',
}

export function ExceptionQueue() {
  const [exceptions, setExceptions]   = useState<Exception[]>([])
  const [loading, setLoading]         = useState(true)
  const [fetchError, setFetchError]   = useState<string | null>(null)
  const [pending, setPending]         = useState<PendingAction | null>(null)
  const [actionLoading, setActionLoading] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setFetchError(null)
    try {
      const resp = await fetch('/api/agents/bank-reconciliation/exceptions')
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
      const data = await resp.json() as unknown
      if (Array.isArray(data)) {
        setExceptions(data as Exception[])
      } else if (data && typeof data === 'object' && 'exceptions' in data) {
        setExceptions((data as { exceptions: Exception[] }).exceptions ?? [])
      } else {
        setExceptions([])
      }
    } catch (err) {
      setFetchError(String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  async function handleAction(payload: ActionPayload) {
    if (!pending) return
    setActionLoading(true)
    setActionError(null)
    try {
      const resp = await fetch(
        `/api/agents/bank-reconciliation/exceptions/${encodeURIComponent(pending.exceptionId)}/${pending.action}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        },
      )
      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`
        try {
          const body = await resp.json()
          if (body.detail) detail = `HTTP ${resp.status} — ${body.detail}`
        } catch { /* non-JSON */ }
        setActionError(detail)
        return
      }
      setPending(null)
      await load()
    } catch (err) {
      setActionError(String(err))
    } finally {
      setActionLoading(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-white uppercase tracking-wider">Exception Queue</h2>
        <button
          onClick={() => void load()}
          disabled={loading}
          className="text-sm text-blue-400 hover:text-blue-300 transition-colors disabled:opacity-50"
        >
          {loading ? 'Loading…' : 'Refresh'}
        </button>
      </div>

      {fetchError && (
        <div className="bg-red-500/10 border-l-4 border-red-500 rounded-r-xl p-4">
          <p className="text-sm text-red-300">{fetchError}</p>
        </div>
      )}

      {loading && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-10 text-center text-slate-400 text-sm">
          Loading exceptions…
        </div>
      )}

      {!loading && !fetchError && exceptions.length === 0 && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-10 text-center text-slate-400 text-sm">
          No exceptions in the queue.
        </div>
      )}

      {!loading && exceptions.length > 0 && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-700 text-left">
                  {['Exception ID', 'Transaction ID', 'Reason', 'Severity', 'Status', 'Amount', 'Actions'].map(h => (
                    <th
                      key={h}
                      className="px-4 py-3 text-xs font-medium text-slate-400 uppercase tracking-wider whitespace-nowrap"
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {exceptions.map((ex, i) => (
                  <tr
                    key={ex.exception_id}
                    className={`border-b border-slate-700/40 transition-colors hover:bg-slate-700/30 ${i % 2 !== 0 ? 'bg-slate-700/10' : ''}`}
                  >
                    <td className="px-4 py-3 font-mono text-xs text-slate-400">
                      {ex.exception_id.slice(0, 8)}…
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-300">
                      {ex.transaction_id}
                    </td>
                    <td className="px-4 py-3 text-slate-300 max-w-xs">
                      <span className="line-clamp-2" title={ex.reason}>{ex.reason}</span>
                    </td>
                    <td className="px-4 py-3"><Badge value={ex.severity} /></td>
                    <td className="px-4 py-3"><Badge value={ex.status} /></td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-300 tabular-nums">
                      {ex.amount != null ? ex.amount.toFixed(2) : '—'}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex gap-1.5">
                        {(['approve', 'reject', 'override'] as Action[]).map(action => (
                          <button
                            key={action}
                            onClick={() => { setActionError(null); setPending({ exceptionId: ex.exception_id, action }) }}
                            className={`px-2.5 py-1 text-xs font-semibold rounded-md transition-colors ${ACTION_STYLES[action]}`}
                          >
                            {action.charAt(0).toUpperCase() + action.slice(1)}
                          </button>
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {pending && (
        <Modal
          title={ACTION_LABELS[pending.action]}
          onConfirm={payload => void handleAction(payload)}
          onCancel={() => { setPending(null); setActionError(null) }}
          loading={actionLoading}
          error={actionError}
        />
      )}
    </div>
  )
}

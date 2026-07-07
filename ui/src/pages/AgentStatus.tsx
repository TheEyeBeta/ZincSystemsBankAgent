import { useState, useEffect, useCallback } from 'react'

export function AgentStatus() {
  const [status, setStatus]   = useState<Record<string, unknown> | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError]     = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const resp = await fetch('/api/agents/bank-reconciliation/status')
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
      const data = await resp.json() as Record<string, unknown>
      setStatus(data)
    } catch (err) {
      setError(String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-white uppercase tracking-wider">Agent Status</h2>
        <button
          onClick={() => void load()}
          disabled={loading}
          className="text-sm text-blue-400 hover:text-blue-300 transition-colors disabled:opacity-50"
        >
          {loading ? 'Loading…' : 'Refresh'}
        </button>
      </div>

      {loading && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-10 text-center text-slate-400 text-sm">
          Loading agent status…
        </div>
      )}

      {error && (
        <div className="bg-red-500/10 border-l-4 border-red-500 rounded-r-xl p-4">
          <p className="text-sm text-red-300">{error}</p>
        </div>
      )}

      {status && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl overflow-hidden">
          <div className="divide-y divide-slate-700/50">
            {Object.entries(status).map(([key, value]) => (
              <div key={key} className="flex items-start gap-4 px-5 py-3.5 hover:bg-slate-700/20 transition-colors">
                <span className="text-xs text-slate-400 uppercase tracking-wider font-medium w-40 shrink-0 mt-0.5">
                  {key.replace(/_/g, ' ')}
                </span>
                <span className="text-sm text-slate-200 font-mono break-all">
                  {formatValue(value)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

function formatValue(v: unknown): string {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'object') return JSON.stringify(v, null, 2)
  return String(v)
}

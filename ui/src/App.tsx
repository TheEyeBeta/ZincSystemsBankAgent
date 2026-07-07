import { useState, useEffect } from 'react'
import { RunReconciliation } from './pages/RunReconciliation'
import { ExceptionQueue }    from './pages/ExceptionQueue'
import { AuditChain }        from './pages/AuditChain'
import { AgentStatus }       from './pages/AgentStatus'

type Tab = 'run' | 'exceptions' | 'audit' | 'status'

interface TabDef {
  id: Tab
  label: string
}

const TABS: TabDef[] = [
  { id: 'run',        label: 'Run Reconciliation' },
  { id: 'exceptions', label: 'Exception Queue' },
  { id: 'audit',      label: 'Audit Chain' },
  { id: 'status',     label: 'Agent Status' },
]

export default function App() {
  const [activeTab, setActiveTab] = useState<Tab>('run')
  const [auditRunId, setAuditRunId] = useState('')

  function handleViewAudit(runId: string) {
    setAuditRunId(runId)
    setActiveTab('audit')
  }

  return (
    <div className="min-h-screen bg-slate-900 text-slate-100 antialiased">
      <header className="sticky top-0 z-40 bg-slate-800/90 backdrop-blur border-b border-slate-700 px-6 py-3.5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 bg-blue-600 rounded-lg flex items-center justify-center font-bold text-white text-sm shrink-0">
            Z
          </div>
          <div>
            <div className="text-sm font-semibold text-white leading-tight">Zinc Systems</div>
            <div className="text-xs text-slate-400 leading-tight">Bank Reconciliation Agent</div>
          </div>
        </div>
        <HealthBadge />
      </header>

      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-6">
        {/* Tab bar */}
        <nav className="flex border-b border-slate-700 mb-6 overflow-x-auto" role="tablist" aria-label="Main navigation">
          {TABS.map(tab => (
            <button
              key={tab.id}
              role="tab"
              aria-selected={activeTab === tab.id}
              aria-controls={`panel-${tab.id}`}
              id={`tab-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              className={`px-4 py-2.5 text-sm font-medium border-b-2 whitespace-nowrap transition-colors ${
                activeTab === tab.id
                  ? 'border-blue-500 text-blue-400'
                  : 'border-transparent text-slate-400 hover:text-slate-200'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </nav>

        {/* Panels */}
        <main>
          <div
            role="tabpanel"
            id="panel-run"
            aria-labelledby="tab-run"
            hidden={activeTab !== 'run'}
          >
            {activeTab === 'run' && <RunReconciliation onViewAudit={handleViewAudit} />}
          </div>

          <div
            role="tabpanel"
            id="panel-exceptions"
            aria-labelledby="tab-exceptions"
            hidden={activeTab !== 'exceptions'}
          >
            {activeTab === 'exceptions' && <ExceptionQueue />}
          </div>

          <div
            role="tabpanel"
            id="panel-audit"
            aria-labelledby="tab-audit"
            hidden={activeTab !== 'audit'}
          >
            {activeTab === 'audit' && <AuditChain initialRunId={auditRunId} />}
          </div>

          <div
            role="tabpanel"
            id="panel-status"
            aria-labelledby="tab-status"
            hidden={activeTab !== 'status'}
          >
            {activeTab === 'status' && <AgentStatus />}
          </div>
        </main>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* Header health badge                                                   */
/* ------------------------------------------------------------------ */

function HealthBadge() {
  const [online, setOnline] = useState<boolean | null>(null)

  useEffect(() => {
    fetch('/health')
      .then(r => setOnline(r.ok))
      .catch(() => setOnline(false))
  }, [])

  if (online === null) {
    return <span className="text-xs text-slate-500">Checking…</span>
  }

  return (
    <span className={`text-xs font-medium px-2.5 py-1 rounded-full border ${
      online
        ? 'bg-green-500/15 text-green-400 border-green-500/30'
        : 'bg-red-500/15   text-red-400   border-red-500/30'
    }`}>
      {online ? 'Operational' : 'Offline'}
    </span>
  )
}

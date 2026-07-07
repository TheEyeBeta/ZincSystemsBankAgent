import { useState, useRef, type DragEvent, type RefObject } from 'react'
import type { RunResult } from '../types'
import { Badge } from '../components/Badge'

interface Props {
  onViewAudit: (runId: string) => void
}

export function RunReconciliation({ onViewAudit }: Props) {
  const [bankFile, setBankFile]     = useState<File | null>(null)
  const [ledgerFile, setLedgerFile] = useState<File | null>(null)
  const [loading, setLoading]       = useState(false)
  const [result, setResult]         = useState<RunResult | null>(null)
  const [error, setError]           = useState<{ status: number; detail: string } | null>(null)
  const [copied, setCopied]         = useState(false)

  const bankRef   = useRef<HTMLInputElement>(null)
  const ledgerRef = useRef<HTMLInputElement>(null)

  async function handleSubmit() {
    if (!bankFile || !ledgerFile) return
    setLoading(true)
    setError(null)
    setResult(null)

    const fd = new FormData()
    fd.append('bank_statement', bankFile)
    fd.append('ledger', ledgerFile)

    try {
      const resp = await fetch('/api/agents/bank-reconciliation/run', {
        method: 'POST',
        body: fd,
      })

      if (!resp.ok) {
        let detail = 'No detail provided.'
        try {
          const body = await resp.json()
          if (typeof body.detail === 'string') detail = body.detail
          else if (body.detail) detail = JSON.stringify(body.detail)
        } catch { /* non-JSON error body */ }
        setError({ status: resp.status, detail })
        return
      }

      const data = await resp.json() as RunResult
      setResult(data)
    } catch (err) {
      setError({ status: 0, detail: String(err) })
    } finally {
      setLoading(false)
    }
  }

  function copyRunId() {
    if (!result?.run_id) return
    navigator.clipboard.writeText(result.run_id).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    })
  }

  const s = result?.summary

  return (
    <div className="space-y-6">
      {/* Upload card */}
      <div className="bg-slate-800 border border-slate-700 rounded-xl p-6">
        <h2 className="text-sm font-semibold text-white uppercase tracking-wider mb-5">Upload Files</h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-5">
          <FileDropZone
            label="Bank Statement"
            hint="CSV from your bank"
            accept=".csv"
            file={bankFile}
            inputRef={bankRef}
            onChange={setBankFile}
          />
          <FileDropZone
            label="Internal Ledger"
            hint="CSV or XLSX from your accounting system"
            accept=".csv,.xlsx"
            file={ledgerFile}
            inputRef={ledgerRef}
            onChange={setLedgerFile}
          />
        </div>

        <button
          onClick={handleSubmit}
          disabled={!bankFile || !ledgerFile || loading}
          className="w-full py-2.5 px-4 bg-blue-600 hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed text-white font-semibold rounded-lg text-sm transition-colors"
        >
          {loading ? 'Running reconciliation…' : 'Run Reconciliation'}
        </button>

        {loading && (
          <div className="mt-3 h-0.5 bg-slate-700 rounded-full overflow-hidden">
            <div className="h-full bg-blue-500 animate-progress rounded-full" />
          </div>
        )}
      </div>

      {/* Error */}
      {error && (
        <div className="bg-red-500/10 border-l-4 border-red-500 rounded-r-xl p-4">
          <p className="text-xs font-semibold text-red-400 uppercase tracking-wider mb-1">
            {error.status > 0 ? `HTTP ${error.status}` : 'Error'}
          </p>
          <p className="text-sm text-red-300">{error.detail}</p>
        </div>
      )}

      {/* Results */}
      {result && (
        <div className="bg-slate-800 border border-slate-700 rounded-xl p-6 space-y-5">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider">Results</h2>
            <Badge value={result.status} />
          </div>

          {/* Run ID */}
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs text-slate-400 uppercase tracking-wider">Run ID</span>
            <code className="text-xs font-mono text-slate-300 bg-slate-900 px-2 py-1 rounded">
              {result.run_id}
            </code>
            <button
              onClick={copyRunId}
              className="text-xs font-medium text-blue-400 hover:text-blue-300 transition-colors"
            >
              {copied ? '✓ Copied' : 'Copy'}
            </button>
          </div>

          {/* Stat grid */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {[
              { label: 'Matched',    value: s?.matched,      color: 'text-green-400' },
              { label: 'Fuzzy',      value: s?.fuzzy_matched, color: 'text-purple-400' },
              { label: 'Escalated',  value: s?.escalated,    color: 'text-amber-400' },
              { label: 'Auto-Fixed', value: s?.auto_fixed,   color: 'text-blue-400' },
            ].map(({ label, value, color }) => (
              <div key={label} className="bg-slate-900 rounded-lg p-4 text-center">
                <div className={`text-3xl font-bold tabular-nums ${color}`}>
                  {value ?? '—'}
                </div>
                <div className="text-xs text-slate-400 mt-1 uppercase tracking-wider">{label}</div>
              </div>
            ))}
          </div>

          {result.error && (
            <div className="bg-red-500/10 border-l-4 border-red-500 rounded-r-lg p-3 text-sm text-red-300">
              {result.error}
            </div>
          )}

          {result.client_notification && (
            <div className="bg-amber-500/10 border-l-4 border-amber-500 rounded-r-lg p-3 text-sm text-amber-300 whitespace-pre-wrap">
              {result.client_notification}
            </div>
          )}

          <button
            onClick={() => onViewAudit(result.run_id)}
            className="inline-flex items-center gap-1.5 text-sm font-medium text-blue-400 hover:text-blue-300 transition-colors"
          >
            View Audit Chain
            <span aria-hidden>→</span>
          </button>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* File drop zone                                                        */
/* ------------------------------------------------------------------ */

interface FileDropZoneProps {
  label: string
  hint: string
  accept: string
  file: File | null
  inputRef: RefObject<HTMLInputElement>
  onChange: (f: File | null) => void
}

function FileDropZone({ label, hint, accept, file, inputRef, onChange }: FileDropZoneProps) {
  const [dragging, setDragging] = useState(false)

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragging(false)
    const f = e.dataTransfer.files[0]
    if (f) onChange(f)
  }

  function clearFile(e: React.MouseEvent) {
    e.stopPropagation()
    onChange(null)
    if (inputRef.current) inputRef.current.value = ''
  }

  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={`Upload ${label}`}
      onClick={() => inputRef.current?.click()}
      onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); inputRef.current?.click() } }}
      onDragOver={e => { e.preventDefault(); setDragging(true) }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
      className={`relative border-2 border-dashed rounded-xl p-5 text-center cursor-pointer transition-colors select-none
        ${dragging
          ? 'border-blue-400 bg-blue-400/5'
          : file
            ? 'border-green-500/60 bg-green-500/5'
            : 'border-slate-600 hover:border-slate-500 hover:bg-slate-700/30'
        }`}
    >
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        className="hidden"
        onChange={e => onChange(e.target.files?.[0] ?? null)}
      />

      {file ? (
        <>
          <div className="text-green-400 mb-1">
            <svg className="w-5 h-5 mx-auto" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
          </div>
          <p className="text-sm font-medium text-green-400 truncate max-w-[180px] mx-auto">{file.name}</p>
          <p className="text-xs text-slate-400 mt-0.5">{(file.size / 1024).toFixed(1)} KB</p>
          <button
            onClick={clearFile}
            aria-label="Remove file"
            className="absolute top-2 right-2 w-5 h-5 flex items-center justify-center text-xs text-slate-400 hover:text-red-400 bg-slate-700 hover:bg-slate-600 rounded-full transition-colors"
          >
            &times;
          </button>
        </>
      ) : (
        <>
          <div className="text-slate-500 mb-2">
            <svg className="w-6 h-6 mx-auto" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" />
            </svg>
          </div>
          <p className="text-sm font-medium text-slate-300">{label}</p>
          <p className="text-xs text-slate-500 mt-0.5">{hint}</p>
        </>
      )}
    </div>
  )
}

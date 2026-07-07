import { useState } from 'react'
import type { ActionPayload } from '../types'

interface ModalProps {
  title: string
  onConfirm: (payload: ActionPayload) => void
  onCancel: () => void
  loading?: boolean
  error?: string | null
}

type FieldKey = keyof ActionPayload

interface FieldDef {
  key: FieldKey
  label: string
  placeholder: string
  multiline?: boolean
}

const FIELDS: FieldDef[] = [
  { key: 'actor_id',           label: 'Actor ID',      placeholder: 'e.g. user_123' },
  { key: 'actor_display_name', label: 'Display Name',  placeholder: 'e.g. Jane Smith' },
  { key: 'actor_role',         label: 'Role',          placeholder: 'e.g. FINANCE_MANAGER' },
  { key: 'reason',             label: 'Reason',        placeholder: 'Reason for this action', multiline: true },
]

const EMPTY: ActionPayload = {
  actor_id: '',
  actor_display_name: '',
  actor_role: '',
  reason: '',
}

export function Modal({ title, onConfirm, onCancel, loading, error }: ModalProps) {
  const [form, setForm] = useState<ActionPayload>(EMPTY)

  function set(field: FieldKey, value: string) {
    setForm(prev => ({ ...prev, [field]: value }))
  }

  const isValid = FIELDS.every(f => form[f.key].trim().length > 0)

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm">
      <div className="w-full max-w-md bg-slate-800 border border-slate-700 rounded-xl shadow-2xl">

        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-700 flex items-center justify-between">
          <h2 className="text-base font-semibold text-white">{title}</h2>
          <button
            onClick={onCancel}
            disabled={loading}
            className="text-slate-400 hover:text-white transition-colors text-lg leading-none"
            aria-label="Close"
          >
            &times;
          </button>
        </div>

        {/* Body */}
        <div className="px-6 py-4 space-y-4">
          {FIELDS.map(({ key, label, placeholder, multiline }) => (
            <div key={key}>
              <label className="block text-xs font-medium text-slate-400 mb-1.5 uppercase tracking-wider">
                {label}
              </label>
              {multiline ? (
                <textarea
                  rows={3}
                  placeholder={placeholder}
                  value={form[key]}
                  onChange={e => set(key, e.target.value)}
                  className="w-full bg-slate-900 border border-slate-600 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-blue-500 resize-none"
                />
              ) : (
                <input
                  type="text"
                  placeholder={placeholder}
                  value={form[key]}
                  onChange={e => set(key, e.target.value)}
                  className="w-full bg-slate-900 border border-slate-600 rounded-lg px-3 py-2 text-sm text-white placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-blue-500"
                />
              )}
            </div>
          ))}

          {error && (
            <div className="bg-red-500/10 border-l-4 border-red-500 rounded-r-lg px-3 py-2 text-sm text-red-300">
              {error}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-4 border-t border-slate-700 flex gap-3 justify-end">
          <button
            onClick={onCancel}
            disabled={loading}
            className="px-4 py-2 text-sm font-medium text-slate-400 hover:text-white transition-colors disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            onClick={() => onConfirm(form)}
            disabled={!isValid || loading}
            className="px-4 py-2 text-sm font-semibold bg-blue-600 hover:bg-blue-700 text-white rounded-lg transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {loading ? 'Submitting…' : 'Confirm'}
          </button>
        </div>

      </div>
    </div>
  )
}

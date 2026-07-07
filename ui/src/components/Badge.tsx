interface BadgeProps {
  value: string
}

const COLOR_MAP: Record<string, string> = {
  COMPLETED:  'bg-green-500/20  text-green-400  border-green-500/30',
  FAILED:     'bg-red-500/20    text-red-400    border-red-500/30',
  HALTED:     'bg-orange-500/20 text-orange-400 border-orange-500/30',
  PENDING:    'bg-yellow-500/20 text-yellow-400 border-yellow-500/30',
  APPROVED:   'bg-green-500/20  text-green-400  border-green-500/30',
  REJECTED:   'bg-red-500/20    text-red-400    border-red-500/30',
  OVERRIDDEN: 'bg-blue-500/20   text-blue-400   border-blue-500/30',
  HIGH:       'bg-red-500/20    text-red-400    border-red-500/30',
  MEDIUM:     'bg-amber-500/20  text-amber-400  border-amber-500/30',
  LOW:        'bg-slate-500/20  text-slate-400  border-slate-500/30',
}

export function Badge({ value }: BadgeProps) {
  const key = (value ?? '').toUpperCase()
  const colors = COLOR_MAP[key] ?? 'bg-slate-500/20 text-slate-300 border-slate-500/30'
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold border ${colors}`}>
      {value}
    </span>
  )
}

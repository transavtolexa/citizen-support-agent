import type { Progress } from './api'
export function Completion({ done, total }: Progress) {
  return (
    <div className="lab-progress">
      <progress value={done} max={total || 1} aria-label="Выполнено заданий" />
      <small>
        {done} из {total}
      </small>
    </div>
  )
}

export function Choice({
  label,
  value,
  children,
  onChange,
  disabled = false,
}: {
  label: string
  value: string
  children: React.ReactNode
  onChange: (value: string) => void
  disabled?: boolean
}) {
  return (
    <label>
      {label}
      <select
        aria-label={label}
        value={value}
        required
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
      >
        {children}
      </select>
    </label>
  )
}

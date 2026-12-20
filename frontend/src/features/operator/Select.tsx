import type { Choices } from './labels'

type Props = {
  label: string
  value: string
  options: Choices
  optional?: boolean
  disabled?: boolean
  change: (value: string) => void
}

export function Select({ label, value, options, optional, disabled, change }: Props) {
  return (
    <label>
      {label}
      <select
        value={value}
        aria-label={label}
        disabled={disabled}
        onChange={(e) => change(e.target.value)}
      >
        {optional && <option value="">Все</option>}
        {value && !options[value] && <option value={value}>{value}</option>}
        {Object.entries(options).map(([key, name]) => (
          <option key={key} value={key}>
            {name}
          </option>
        ))}
      </select>
    </label>
  )
}

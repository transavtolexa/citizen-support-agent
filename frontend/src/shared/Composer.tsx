import { ArrowUp, Square } from 'lucide-react'
import { useLayoutEffect, useRef } from 'react'
import { Button } from './ui'

type Props = {
  value: string
  onChange: (value: string) => void
  onSend: () => void
  onStop?: () => void
  disabled?: boolean
  placeholder: string
  operator?: boolean
}

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  disabled,
  placeholder,
  operator,
}: Props) {
  const ref = useRef<HTMLTextAreaElement>(null)
  useLayoutEffect(() => {
    const input = ref.current
    if (!input) return
    input.style.height = 'auto'
    input.style.height = input.scrollHeight + 'px'
  }, [value])
  const action = onStop ? 'Остановить' : operator ? 'Отправить ответ' : 'Отправить'
  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault()
        if (disabled) return
        if (onStop) onStop()
        else if (value.trim()) onSend()
        ref.current?.focus()
      }}
    >
      <textarea
        ref={ref}
        autoComplete="off"
        readOnly={disabled}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (
            event.key === 'Enter' &&
            !event.shiftKey &&
            !event.nativeEvent.isComposing &&
            !window.matchMedia('(pointer:coarse)').matches
          ) {
            event.preventDefault()
            if (!onStop) event.currentTarget.form?.requestSubmit()
          }
        }}
        aria-label={operator ? 'Ответ оператора' : 'Ваш вопрос'}
        rows={1}
        placeholder={placeholder}
        maxLength={operator ? 4000 : 2000}
      />
      <Button
        className="flex-none"
        variant="send"
        type="submit"
        disabled={disabled}
        title={action}
        aria-label={action}
      >
        {onStop ? <Square /> : <ArrowUp />}
      </Button>
    </form>
  )
}

import { lazy, Suspense, useLayoutEffect, useRef, type ReactNode } from 'react'
import { Headset } from 'lucide-react'
import { Mark } from './Artwork'
import type { Message } from './contracts'
import { Sources } from './Sources'
import { Button, ErrorNote } from './ui'

const Markdown = lazy(() => import('./Markdown'))

function Line({
  message,
  operator,
  children,
}: {
  message: Message
  operator: boolean
  children?: ReactNode
}) {
  if (message.role === 'system')
    return (
      <div className="note">
        {message.text}
        <Sources sources={message.sources} />
      </div>
    )
  const mine = message.role === (operator ? 'operator' : 'citizen')
  const agent = message.role === 'agent'
  const name = agent
    ? message.author || 'Налоговый помощник'
    : message.role === 'citizen'
      ? 'Гражданин'
      : 'Оператор · ' + (message.author || 'Специалист')
  return (
    <div className={mine ? 'line me' : message.role === 'citizen' ? 'line visitor' : 'line'}>
      {!operator && !mine && <div className="avatar">{agent ? <Mark /> : <Headset />}</div>}
      <div className="message">
        {!mine && <div className="speaker">{name}</div>}
        <div className="bubble">
          {message.role === 'citizen' ? (
            message.text
          ) : (
            <Suspense fallback={message.text}>
              <Markdown text={message.text} />
            </Suspense>
          )}
          <Sources sources={message.sources} />
        </div>
        {children}
      </div>
    </div>
  )
}

type Props = {
  messages: Message[]
  operator?: boolean
  loadEarlier?: () => void
  fetchingEarlier?: boolean
  error?: Error | null
  pendingText?: string
  controls?: (message: Message, isLast: boolean) => ReactNode
  children?: ReactNode
}

export function Thread({
  messages,
  operator = false,
  loadEarlier,
  fetchingEarlier,
  error,
  pendingText,
  controls,
  children,
}: Props) {
  const scroll = useRef<HTMLDivElement>(null)
  const before = useRef(0)
  const atEnd = useRef(true)
  const last = messages.at(-1)
  useLayoutEffect(() => {
    const el = scroll.current!
    atEnd.current = true
    el.scrollTop = el.scrollHeight
  }, [last?.id, pendingText])
  useLayoutEffect(() => {
    // Mobile operator tabs can load a thread while hidden. Follow the end when
    // it becomes visible or Markdown finishes layout, unless reading older messages.
    if (typeof ResizeObserver === 'undefined') return
    const el = scroll.current!
    const observer = new ResizeObserver(() => {
      if (el.clientHeight && atEnd.current && !before.current) el.scrollTop = el.scrollHeight
    })
    observer.observe(el)
    observer.observe(el.firstElementChild!)
    return () => observer.disconnect()
  }, [])
  useLayoutEffect(() => {
    const el = scroll.current!
    if (!fetchingEarlier && before.current) {
      el.scrollTop += el.scrollHeight - before.current
      before.current = 0
    }
  }, [fetchingEarlier])
  return (
    <div
      className="scroller"
      ref={scroll}
      id={operator ? 'opThread' : 'scroll'}
      role="region"
      aria-label="Переписка"
      tabIndex={0}
      onScroll={({ currentTarget: el }) => {
        if (el.clientHeight) atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight <= 2
      }}
    >
      <div id={operator ? undefined : 'messages'} role="log" aria-live="polite">
        {loadEarlier && (
          <div className="text-center mb-5">
            <Button
              size="sm"
              disabled={fetchingEarlier}
              onClick={() => {
                before.current = scroll.current!.scrollHeight
                loadEarlier()
              }}
            >
              {fetchingEarlier ? 'Загружаю…' : 'Ранние сообщения'}
            </Button>
          </div>
        )}
        {error && <ErrorNote error={error} />}
        {messages.map((m) => (
          <Line key={m.id} message={m} operator={operator}>
            {controls?.(m, m === last)}
          </Line>
        ))}
        {pendingText && (
          <div className="line me opacity-75">
            <div className="message">
              <div className="bubble">{pendingText}</div>
              <small>Отправляется…</small>
            </div>
          </div>
        )}
        {children}
      </div>
    </div>
  )
}

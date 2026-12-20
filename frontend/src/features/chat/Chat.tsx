import { useState, lazy, Suspense } from 'react'
import { Link } from 'react-router'
import * as Dialog from '@radix-ui/react-dialog'
import { Headset, ShieldCheck, Menu } from 'lucide-react'
import type { Session } from '../../shared/contracts'
import { Button, Confirm, ErrorNote, Loading } from '../../shared/ui'
import { Composer } from '../../shared/Composer'
import { Thread } from '../../shared/Thread'
import { Header } from '../../app/Header'
import { HistoryPanel, chatStates } from './History'
import { Feedback } from './Feedback'
import { useUI } from '../../app/store'
import { useChat } from './useChat'

const Welcome = lazy(() => import('./Welcome'))
const stages = {
  analyzing: 'Разбираю вопрос…',
  searching: 'Ищу информацию в официальных источниках…',
  verifying: 'Проверяю ответ…',
}

type Props = { session: Session; id: number }

function MobileHistory({ session, id }: Props) {
  const [open, setOpen] = useState(false)
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>
        <Button variant="icon" id="menu" aria-label="История диалогов">
          <Menu />
        </Button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay id="curtain" />
        <Dialog.Content className="mobile-nav" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">История диалогов</Dialog.Title>
          <HistoryPanel session={session} id={id} close={() => setOpen(false)} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function ChatComposer({
  id,
  send,
  disabled,
  active,
  onStop,
}: {
  id: number
  send: (text: string) => void
  disabled: boolean
  active: boolean
  onStop?: () => void
}) {
  const key = 'chat:' + id
  const draft = useUI((s) => s.drafts[key] ?? '')
  const write = useUI((s) => s.setDraft)
  return (
    <Composer
      value={draft}
      onChange={(value) => write(key, value)}
      onSend={() => send(draft)}
      disabled={disabled}
      onStop={onStop}
      placeholder={
        active ? 'Напишите оператору' : id ? 'Введите сообщение' : 'Задайте вопрос о налогах'
      }
    />
  )
}

export function Chat({ session, id, reconnecting }: Props & { reconnecting: boolean }) {
  const { conversation: c, history, messages, mutation, perform, checkStatus } = useChat(id)
  const waiting = c?.status === 'waiting'
  const active = c?.status === 'active'
  const closed = c?.status === 'closed'
  const busy = c?.stage && c.stage !== 'failed' ? c.stage : null
  const pending = mutation.isPending
  const pendingText =
    pending && mutation.variables?.action === 'messages' ? mutation.variables.text : undefined
  const handoff = () => perform('handoff')
  const send = (question: string) => perform('messages', question.trim())
  const unavailable = !!id && !c
  const canSend = !closed && !busy && !pending && !unavailable
  const last = mutation.variables
  const home = !id && !pendingText
  const preparing = ['pending', 'loading', 'indexing'].includes(session.knowledge.state)
  const confirmed = last?.action === 'handoff' && (waiting || active || closed)
  return (
    <>
      <Header session={session} mobileMenu={<MobileHistory session={session} id={id} />}>
        {!closed && !waiting && !active && (
          <Button
            id="operatorHelp"
            aria-label="Позвать оператора"
            onClick={handoff}
            disabled={pending || unavailable}
          >
            <Headset />
            <span>Позвать оператора</span>
          </Button>
        )}
      </Header>
      <div className="workspace">
        <HistoryPanel id={id} session={session} />
        <main className="stage">
          {reconnecting && (
            <div className="banner" role="status">
              Восстанавливаю связь. История будет обновлена автоматически.
            </div>
          )}
          {session.knowledge.state !== 'ready' && (
            <div className="banner" role="status">
              {preparing && <strong>Готовим базу знаний. </strong>}
              {session.knowledge.detail}
              {preparing && (
                <div>
                  При первом запуске автоматические ответы станут доступны после подготовки. Уже
                  можно позвать оператора.
                </div>
              )}
            </div>
          )}
          {c && (
            <div id="threadTop">
              <div className="grow">
                <h2 className="ellipsis">{c.title}</h2>
                <small>
                  {chatStates[c.status]}
                  {active && ' · ' + c.operator}
                  {(active || waiting) && c.appeal_id && ' · № ' + c.appeal_id}
                </small>
              </div>
              {!closed && (
                <Confirm
                  title="Завершить диалог?"
                  confirm="Завершить"
                  description={
                    waiting
                      ? 'Ожидание оператора будет отменено. Переписка останется в истории.'
                      : 'Переписку можно будет прочитать в истории. Возобновить диалог будет нельзя.'
                  }
                  onConfirm={() => perform('close')}
                >
                  <Button variant="link" id="dismissChat" disabled={pending}>
                    Завершить
                  </Button>
                </Confirm>
              )}
            </div>
          )}
          {home ? (
            <Suspense
              fallback={
                <div className="scroller">
                  <Loading />
                </div>
              }
            >
              <Welcome ask={send} />
            </Suspense>
          ) : unavailable ? (
            <div className="scroller">
              {history.error ? (
                <ErrorNote error={history.error} retry={() => history.refetch()} />
              ) : (
                <Loading />
              )}
            </div>
          ) : (
            <Thread
              messages={messages}
              pendingText={pendingText}
              error={history.error}
              fetchingEarlier={history.isFetchingNextPage}
              loadEarlier={history.hasNextPage ? () => history.fetchNextPage() : undefined}
              controls={(message, isLast) => (
                <>
                  {message.role !== 'citizen' && message.role !== 'system' && !closed && (
                    <Feedback
                      message={message}
                      conversationId={id}
                      canContinue={canSend && isLast}
                      followUp={send}
                    />
                  )}
                  {canSend && isLast && !active && message.choices.length > 0 && (
                    <div className="chips">
                      {message.choices.map((choice) => (
                        <Button
                          key={choice}
                          size="sm"
                          onClick={() =>
                            choice === 'Позвать оператора' ? handoff() : send(choice)
                          }
                        >
                          {choice}
                        </Button>
                      ))}
                    </div>
                  )}
                </>
              )}
            >
              {busy && <Loading>{stages[busy]}</Loading>}
              {c?.stage === 'failed' && !closed && !active && (
                <div className="note">
                  Не удалось подготовить ответ.
                  <Button size="sm" disabled={pending} onClick={() => perform('retry')}>
                    Повторить запрос
                  </Button>
                </div>
              )}
            </Thread>
          )}
          <div id="dock">
            {mutation.error && last && !confirmed && (
              <ErrorNote error={mutation.error} retry={() => perform(last.action, last.text)}>
                {(last.action === 'handoff' || last.action === 'messages') && (
                  <>
                    {checkStatus && (
                      <Button size="sm" onClick={checkStatus}>
                        Проверить статус
                      </Button>
                    )}{' '}
                    <a
                      href="https://www.nalog.gov.ru/rn77/service/obr_fts/"
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      Связаться с ФНС
                    </a>
                  </>
                )}
              </ErrorNote>
            )}
            {closed ? (
              <div id="closed">
                <span>Диалог завершён</span>
                <Button asChild size="sm">
                  <Link to="/">Новый диалог</Link>
                </Button>
              </div>
            ) : (
              <ChatComposer
                id={id}
                send={send}
                active={active}
                disabled={pending || unavailable}
                onStop={busy ? () => perform('cancel') : undefined}
              />
            )}
            <p className="privacy">
              <ShieldCheck />
              <span>
                Не указывайте персональные данные. Учебный чат не регистрирует обращения в ФНС.
              </span>
            </p>
          </div>
        </main>
      </div>
    </>
  )
}

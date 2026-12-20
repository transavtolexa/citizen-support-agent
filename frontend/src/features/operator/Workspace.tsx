import { useState } from 'react'
import { Button, Confirm, ErrorNote, Loading } from '../../shared/ui'
import { Thread } from '../../shared/Thread'
import { useUpdates } from '../../shared/live'
import { Registry, useRegistry, type View } from './Registry'
import { TaskCard } from './TaskCard'
import { Reply } from './Reply'
import { priorities, statuses } from './labels'
import { useCard, useChange } from './useCard'
import { clearAppeal } from './drafts'

const tabs = { registry: 'Обращения', opView: 'Диалог', inspect: 'Разбор' }

type DetailsProps = {
  id: number
  view: (tab: View, selected: number) => void
  showChat: () => void
  pin: (id: number) => void
}

function Details({ id, view, showChat, pin }: DetailsProps) {
  const query = useCard(id)
  const { submit, pending, error } = useChange(id)
  const appeal = query.data?.pages[0]
  if (!query.data || !appeal)
    return (
      <>
        <section className="stage" id="opView">
          {query.error ? (
            <ErrorNote error={query.error} retry={() => query.refetch()} />
          ) : (
            <Loading />
          )}
        </section>
        <aside id="inspect">
          {query.error ? (
            <ErrorNote error={query.error} retry={() => query.refetch()} />
          ) : (
            <Loading />
          )}
        </aside>
      </>
    )
  const waiting = appeal.status === 'WAITING_FOR_OPERATOR'
  const editable = appeal.status === 'IN_PROGRESS' && appeal.mine
  const messages = query.data.pages.toReversed().flatMap((page) => page.messages)
  function claim() {
    pin(id)
    submit('claim', {}, () => view('active', id))
  }
  function resolve() {
    pin(id)
    submit('resolve', {}, () => {
      clearAppeal(id)
      view('all', id)
    })
  }
  return (
    <>
      <section id="opView" className="stage">
        <div className="ticketBar">
          <div className="grow">
            <h2>Обращение № {id}</h2>
            <small>
              {statuses[appeal.status]}
              {appeal.operator && ' · ' + appeal.operator}
            </small>
          </div>
          {waiting && (
            <Button variant="primary" size="sm" disabled={pending} onClick={claim}>
              Взять в работу
            </Button>
          )}
          {editable && (
            <Confirm
              title="Завершить обращение?"
              confirm="Завершить"
              description="Проверьте, что все задачи разобраны. Диалог останется в реестре. Отправить новое сообщение после завершения будет нельзя."
              onConfirm={resolve}
            >
              <Button
                size="sm"
                disabled={pending || !appeal.has_operator_reply}
                title={appeal.has_operator_reply ? undefined : 'Сначала отправьте ответ гражданину'}
              >
                Завершить
              </Button>
            </Confirm>
          )}
        </div>
        {error && <ErrorNote error={error} />}
        <Thread
          operator
          messages={messages}
          error={query.error}
          fetchingEarlier={query.isFetchingNextPage}
          loadEarlier={query.hasNextPage ? () => query.fetchNextPage() : undefined}
        />
        <div id="opCompose">
          {editable ? (
            <Reply id={id} />
          ) : (
            <small>
              {waiting ? 'Чтобы ответить, возьмите обращение в работу.' : 'Доступно для просмотра'}
            </small>
          )}
        </div>
      </section>
      <aside id="inspect" aria-label="Разбор обращения">
        <h2>Разбор обращения</h2>
        <div className="why">
          <b>Приоритет · {priorities[appeal.priority]}</b>
          {appeal.priority_reason}
        </div>
        {!appeal.tasks.length && <p className="empty">Задачи пока не выделены</p>}
        {appeal.tasks.map((task, index) => (
          <TaskCard
            key={task.task_id}
            task={task}
            id={id}
            editable={editable}
            position={index + 1}
            showChat={showChat}
          />
        ))}
      </aside>
    </>
  )
}

export function Workspace() {
  const [tab, setTab] = useState<keyof typeof tabs>('registry')
  const state = useRegistry()
  const reconnecting = useUpdates(true)
  function showChat() {
    setTab('opView')
  }
  return (
    <>
      {reconnecting && (
        <div className="banner" role="status">
          Восстанавливаю связь с сервером…
        </div>
      )}
      <main id="operator" data-tab={tab}>
        <nav id="opNav" aria-label="Разделы оператора">
          {(Object.keys(tabs) as (keyof typeof tabs)[]).map((key) => (
            <button
              key={key}
              className={tab === key ? 'on' : ''}
              aria-pressed={tab === key}
              onClick={() => setTab(key)}
            >
              {tabs[key]}
            </button>
          ))}
        </nav>
        <Registry
          state={state}
          select={(id) => {
            state.pin(id)
            showChat()
          }}
        />
        {state.selected ? (
          <Details
            key={state.selected}
            id={state.selected}
            view={state.changeView}
            pin={state.pin}
            showChat={showChat}
          />
        ) : (
          <>
            <section className="stage" id="opView">
              <div className="ticketBar">
                <h2>Диалог</h2>
              </div>
              <p className="empty">Выберите обращение в другом разделе</p>
            </section>
            <aside id="inspect">
              <p className="empty">Нет обращения для разбора</p>
            </aside>
          </>
        )}
      </main>
    </>
  )
}

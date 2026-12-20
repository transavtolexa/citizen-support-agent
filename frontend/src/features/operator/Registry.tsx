import { useState } from 'react'
import { ChevronLeft, ChevronRight, SlidersHorizontal } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import type { Appeal, Page } from '../../shared/contracts'
import { get, queryString } from '../../shared/api'
import { useSearch } from '../../shared/live'
import { Button, ErrorNote, Loading } from '../../shared/ui'
import { categories, priorities, recipientName, recipients, statuses } from './labels'
import { Select } from './Select'

const tabs = { waiting: 'Очередь', active: 'В работе', all: 'Реестр' }
export type View = keyof typeof tabs
const defaults = {
  category: '',
  priority: '',
  recipient: '',
  status: '',
  requires_human: '',
  sort: 'date',
}
const limit = 30
const date = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
})

export function useRegistry() {
  const [view, setView] = useState<View>('waiting')
  const [filters, setFilters] = useState(defaults)
  const [offset, setOffset] = useState(0)
  const [search, setSearch] = useState('')
  const [pinned, pin] = useState<number | null>(null)
  const q = useSearch(search)
  const params = {
    ...filters,
    view,
    q,
    limit,
    offset,
    sort: view === 'waiting' ? 'priority' : filters.sort,
  }
  const query = useQuery({
    queryKey: ['registry', params],
    queryFn: ({ signal }) => get<Page<Appeal>>('/operator/appeals' + queryString(params), signal),
    staleTime: 0,
  })
  const data = query.data
  function page(value: number) {
    setOffset(value)
    pin(null)
  }
  function reset() {
    setFilters(defaults)
    setSearch('')
    page(0)
  }
  function changeView(next: View, selected: number | null = null) {
    reset()
    setView(next)
    pin(selected)
  }
  return {
    query,
    view,
    changeView,
    filters,
    reset,
    offset,
    page,
    search,
    pin,
    selected: pinned ?? data?.items[0]?.appeal_id,
    find: (value: string) => {
      setSearch(value)
      page(0)
    },
    update: (key: keyof typeof defaults) => (value: string) => {
      setFilters({ ...filters, [key]: value })
      page(0)
    },
  }
}

function Ticket({ item }: { item: Appeal }) {
  const summary = [...new Set(item.tasks.map((task) => categories[task.category]))].join(', ')
  const agents = [...new Set(item.tasks.map((task) => recipientName(task.recipient)))].join(', ')
  const when = item.queued_at ?? item.created_at
  return (
    <>
      <span className="row">
        <small>
          № {item.appeal_id} · <time dateTime={when}>{date.format(new Date(when))}</time>
        </small>
        <span className={'tag ' + item.priority.toLowerCase()}>{priorities[item.priority]}</span>
      </span>
      <strong className="line-clamp-3">{item.summary}</strong>
      {summary && (
        <small>
          {summary} · {agents}
        </small>
      )}
      <small>
        {statuses[item.status]}
        {item.requires_human ? ' · Нужен человек' : ''}
      </small>
    </>
  )
}

export function Registry({
  state,
  select,
}: {
  state: ReturnType<typeof useRegistry>
  select: (id: number) => void
}) {
  const [open, setOpen] = useState(false)
  const { query, view, filters, update, offset, page } = state
  const { data } = query
  const changed = (Object.keys(defaults) as (keyof typeof defaults)[]).some(
    (key) => filters[key] !== defaults[key],
  )
  return (
    <section id="registry" aria-label="Обращения">
      <div className="row justify-between">
        <h2>Обращения {data && <small>{data.total}</small>}</h2>
        <Button
          variant="icon"
          aria-expanded={open}
          aria-label="Фильтры"
          className={changed ? 'filtered' : ''}
          onClick={() => setOpen(!open)}
        >
          <SlidersHorizontal />
        </Button>
      </div>
      <div className="seg">
        {(Object.keys(tabs) as View[]).map((key) => (
          <button
            key={key}
            className={view === key ? 'on' : ''}
            aria-pressed={view === key}
            onClick={() => state.changeView(key)}
          >
            {tabs[key]}
          </button>
        ))}
      </div>
      <input
        type="search"
        maxLength={150}
        aria-label="Поиск по обращениям"
        placeholder="Номер или тема"
        value={state.search}
        onChange={(e) => state.find(e.target.value)}
      />
      {open && (
        <div className="filters">
          <Select
            label="Категория"
            optional
            value={filters.category}
            options={categories}
            change={update('category')}
          />
          <Select
            label="Приоритет"
            optional
            value={filters.priority}
            options={priorities}
            change={update('priority')}
          />
          <Select
            label="Адресат"
            optional
            value={filters.recipient}
            options={recipients}
            change={update('recipient')}
          />
          {view === 'all' && (
            <Select
              label="Статус"
              optional
              value={filters.status}
              options={statuses}
              change={update('status')}
            />
          )}
          <Select
            label="Нужен человек"
            optional
            value={filters.requires_human}
            options={{ true: 'Да', false: 'Нет' }}
            change={update('requires_human')}
          />
          {view !== 'waiting' && (
            <Select
              label="Сортировка"
              value={filters.sort}
              options={{ date: 'Сначала новые', priority: 'По приоритету' }}
              change={update('sort')}
            />
          )}
          <Button variant="link" onClick={state.reset}>
            Сбросить фильтры
          </Button>
        </div>
      )}
      <div id="tickets">
        {query.isPending && <Loading />}
        {query.error && <ErrorNote error={query.error} retry={() => query.refetch()} />}
        {data && !data.items.length && (
          <p className="empty">{state.search || changed ? 'Ничего не найдено' : 'Нет обращений'}</p>
        )}
        {data?.items.map((item) => (
          <button
            key={item.appeal_id}
            aria-current={state.selected === item.appeal_id ? 'true' : undefined}
            className={state.selected === item.appeal_id ? 'ticket current' : 'ticket'}
            onClick={() => select(item.appeal_id)}
          >
            <Ticket item={item} />
          </button>
        ))}
      </div>
      {data && (offset > 0 || data.total > limit) && (
        <nav className="row justify-between" aria-label="Страницы обращений">
          <Button
            variant="icon"
            aria-label="Предыдущая страница"
            disabled={!offset}
            onClick={() => page(offset - limit)}
          >
            <ChevronLeft />
          </Button>
          <small>
            {offset / limit + 1} из {Math.max(1, Math.ceil(data.total / limit))}
          </small>
          <Button
            variant="icon"
            aria-label="Следующая страница"
            disabled={offset + limit >= data.total}
            onClick={() => page(offset + limit)}
          >
            <ChevronRight />
          </Button>
        </nav>
      )}
    </section>
  )
}

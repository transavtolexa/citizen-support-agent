import { useState } from 'react'
import { Link } from 'react-router'
import { useInfiniteQuery } from '@tanstack/react-query'
import {
  ArrowUpRight,
  CircleCheck,
  Clock3,
  Headset,
  MessageSquare,
  PanelsTopLeft,
  Plus,
  Search,
} from 'lucide-react'
import { get, queryString } from '../../shared/api'
import { useSearch } from '../../shared/live'
import type { Conversation, Page, Session } from '../../shared/contracts'
import { Button, ErrorNote, Loading } from '../../shared/ui'
import { About } from '../../app/Header'

export const chatStates = {
  chat: 'Чат с помощником',
  question: 'Нужно уточнение',
  waiting: 'Ожидает оператора',
  active: 'Оператор подключён',
  closed: 'Диалог завершён',
}
const icons = {
  chat: MessageSquare,
  question: MessageSquare,
  waiting: Clock3,
  active: Headset,
  closed: CircleCheck,
}

function group(iso: string) {
  const now = new Date()
  const date = new Date(iso)
  now.setHours(0, 0, 0, 0)
  date.setHours(0, 0, 0, 0)
  const days = Math.round((now.getTime() - date.getTime()) / 86400000)
  if (days < 1) return 'Сегодня'
  if (days === 1) return 'Вчера'
  if (days < 7) return 'Последние 7 дней'
  return 'Ранее'
}

function List({ id, close, search }: { id: number; close?: () => void; search: string }) {
  const q = useSearch(search)
  const history = useInfiniteQuery({
    queryKey: ['conversations', q],
    initialPageParam: 0,
    queryFn: ({ signal, pageParam }) =>
      get<Page<Conversation>>(
        '/conversations' + queryString({ q, offset: pageParam, limit: 50 }),
        signal,
      ),
    getNextPageParam: (page, _pages, offset) =>
      page.items.length && offset + page.items.length < page.total
        ? offset + page.items.length
        : undefined,
  })
  const items = history.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <nav className="history" aria-label="История диалогов">
      {history.isPending && <Loading />}
      {history.error && <ErrorNote error={history.error} retry={() => history.refetch()} />}
      {history.isSuccess && !items.length && (
        <p className="empty">{q ? 'Диалогов не найдено' : 'Здесь появятся ваши диалоги'}</p>
      )}
      {items.map((item, index) => {
        const stamp = group(item.updated_at)
        const prev = items[index - 1]
        const Icon = icons[item.status]
        return (
          <div key={item.id}>
            {(!prev || stamp !== group(prev.updated_at)) && <div className="stamp">{stamp}</div>}
            <Link
              to={'/chat/' + item.id}
              className={id === item.id ? 'hist active' : 'hist'}
              onClick={close}
              aria-current={id === item.id ? 'page' : undefined}
              title={item.title + ' · ' + chatStates[item.status]}
            >
              <Icon />
              <span className="ellipsis">{item.title}</span>
              <span className="sr-only">{chatStates[item.status]}</span>
              {item.unread && item.id !== id && <i aria-label="Новый ответ" />}
            </Link>
          </div>
        )
      })}
      {history.hasNextPage && (
        <Button size="sm" disabled={history.isFetching} onClick={() => history.fetchNextPage()}>
          Ещё диалоги
        </Button>
      )}
    </nav>
  )
}

export function HistoryPanel({
  session,
  id,
  close,
}: {
  session: Session
  id: number
  close?: () => void
}) {
  const [search, setSearch] = useState('')
  const [visible, setVisible] = useState(false)
  return (
    <aside className={close ? 'sidebar open' : 'sidebar'} aria-label="Диалоги">
      <Button asChild variant="primary" className="new-chat">
        <Link
          to="/"
          onClick={() => {
            setSearch('')
            setVisible(false)
            close?.()
          }}
        >
          <Plus />
          Новый диалог
        </Link>
      </Button>
      <div className="row history-top">
        <h2>История</h2>
        <Button
          variant="icon"
          className="searchToggle"
          aria-label="Поиск по истории"
          aria-expanded={visible}
          onClick={() => {
            setVisible(!visible)
            setSearch('')
          }}
        >
          <Search />
        </Button>
      </div>
      {visible && (
        <input
          autoFocus
          type="search"
          maxLength={150}
          className="historySearch"
          placeholder="Поиск по диалогам"
          aria-label="Поиск по диалогам"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      )}
      <List id={id} search={search} close={close} />
      <div className="side-foot">
        <About session={session} />
        <Button variant="menu" asChild>
          <Link to="/operator">
            <PanelsTopLeft />
            Кабинет оператора
            <ArrowUpRight />
          </Link>
        </Button>
      </div>
    </aside>
  )
}

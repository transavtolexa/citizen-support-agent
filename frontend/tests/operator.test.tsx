import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, test } from 'vitest'
import { server } from '../src/mocks/server'
import { session } from '../src/mocks/fixtures'
import { appeal, task } from '../src/mocks/appeal'
import { clearDrafts } from '../src/features/operator/drafts'
import { renderApp } from './render'

const path = '/api/v1/operator/appeals'
let card = appeal()
beforeEach(() => {
  card = appeal()
  clearDrafts()
  server.use(
    http.get(path, () => HttpResponse.json({ total: 1, items: [card] })),
    http.get(path + '/1', () => HttpResponse.json(card)),
  )
})

test('рабочее место открывается после входа и скрывается при выходе', async () => {
  const user = userEvent.setup()
  let loginName = ''
  server.use(
    http.post('/api/v1/operator/login', async ({ request }) => {
      loginName = ((await request.json()) as { name: string }).name
      return HttpResponse.json({ ...session, operator: loginName })
    }),
    http.post('/api/v1/operator/logout', () => HttpResponse.json(session)),
  )
  renderApp('/operator')
  await user.type(await screen.findByLabelText('Имя'), 'Анна')
  await user.type(screen.getByLabelText('Пароль'), 'test-only')
  expect(screen.queryByText('Взять в работу')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Войти' }))
  expect(await screen.findByText('Взять в работу')).toBeVisible()
  expect(loginName).toEqual('Анна')
  await user.click(screen.getByLabelText('Меню профиля'))
  await user.click(await screen.findByText('Выйти из кабинета'))
  expect(await screen.findByLabelText('Пароль')).toBeVisible()
  expect(screen.queryByText('Взять в работу')).toBeNull()
})

test('показывает первый приоритет из серверной очереди, совмещает фильтры реестра', async () => {
  const user = userEvent.setup()
  let params = {}
  server.use(
    http.get(path, ({ request }) => {
      params = Object.fromEntries(new URL(request.url).searchParams.entries())
      return HttpResponse.json({
        total: 2,
        items: [card, { ...card, summary: 'Обычное обращение', priority: 'NORMAL', appeal_id: 2 }],
      })
    }),
  )
  renderApp('/operator', 'Анна')
  expect(await screen.findByText('Обращение № 1')).toBeVisible()
  expect(params).toMatchObject({ view: 'waiting', sort: 'priority' })
  const registry = within(screen.getByRole('region', { name: 'Обращения' }))
  await user.click(registry.getByText('Реестр'))
  await user.click(registry.getByLabelText('Фильтры'))
  await user.selectOptions(registry.getByLabelText('Приоритет'), 'URGENT')
  await user.selectOptions(registry.getByLabelText('Категория'), 'ACCOUNT')
  await user.selectOptions(registry.getByLabelText('Адресат'), 'TECH_SUPPORT')
  await user.selectOptions(registry.getByLabelText('Нужен человек'), 'true')
  await user.selectOptions(registry.getByLabelText('Статус'), 'WAITING_FOR_OPERATOR')
  await user.type(registry.getByLabelText('Поиск по обращениям'), 'кабинет')
  await waitFor(() =>
    expect(params).toMatchObject({
      view: 'all',
      sort: 'date',
      priority: 'URGENT',
      category: 'ACCOUNT',
      recipient: 'TECH_SUPPORT',
      q: 'кабинет',
      requires_human: 'true',
      status: 'WAITING_FOR_OPERATOR',
    }),
  )
})

test('закрепляет карточку, редактирует рабочий черновик и отправляет ответ с источником', async () => {
  const user = userEvent.setup()
  let reply: unknown
  server.use(
    http.post(path + '/1/claim', () => {
      card = { ...card, operator: 'Анна', mine: true, status: 'IN_PROGRESS' }
      return HttpResponse.json({ ok: true })
    }),
    http.patch(path + '/1/tasks/1', async ({ request }) => {
      card.tasks[0] = { ...task(), ...((await request.json()) as object), original: task() }
      return HttpResponse.json({ ok: true })
    }),
    http.post(path + '/1/messages', async ({ request }) => {
      reply = await request.json()
      return HttpResponse.json({ ok: true })
    }),
  )
  renderApp('/operator', 'Анна')
  await user.click(await screen.findByText('Взять в работу'))
  const first = within(screen.getAllByRole('article')[0]!)
  await screen.findByLabelText('Ответ оператора')
  await user.selectOptions(first.getByLabelText('Категория'), 'ACCOUNT')
  expect(first.getByLabelText('Адресат')).toHaveValue('TECH_SUPPORT')
  await user.selectOptions(first.getByLabelText('Приоритет'), 'HIGH')
  await user.clear(first.getByLabelText('Рабочий текст'))
  await user.type(first.getByLabelText('Рабочий текст'), 'Проверьте кабинет.')
  await user.click(first.getByText('Сохранить'))
  expect(await first.findByText('Изменения сохранены')).toBeVisible()
  expect(first.getByText('Исходное решение помощника')).toBeVisible()
  expect(card.tasks[0]).toMatchObject({
    priority: 'HIGH',
    category: 'ACCOUNT',
    working_draft: 'Проверьте кабинет.',
    recipient: 'TECH_SUPPORT',
  })
  await user.click(first.getByText('Вставить в ответ'))
  expect(screen.getByLabelText('Ответ оператора')).toHaveValue('Проверьте кабинет.')
  await user.click(screen.getByLabelText('Отправить ответ'))
  await waitFor(() => expect(reply).toEqual({ text: 'Проверьте кабинет.', source_ids: ['fns1'] }))
})

test('при конфликте другой оператор видит актуальный статус без возможности ответа', async () => {
  const user = userEvent.setup()
  server.use(
    http.post(path + '/1/claim', () => {
      card = { ...card, status: 'IN_PROGRESS', operator: 'Иван' }
      return HttpResponse.json({ detail: 'Обращение уже взяли' }, { status: 409 })
    }),
  )
  renderApp('/operator', 'Анна')
  await user.click(await screen.findByText('Взять в работу'))
  expect(await screen.findByRole('alert')).toHaveTextContent('Обращение уже взяли')
  expect(await screen.findByText('В работе · Иван')).toBeVisible()
  expect(screen.queryByLabelText('Ответ оператора')).toBeNull()
  expect(screen.getAllByLabelText('Рабочий текст')[0]).toHaveAttribute('readonly')
})

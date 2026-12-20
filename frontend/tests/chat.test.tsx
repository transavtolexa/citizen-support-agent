import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, test } from 'vitest'
import { conversation, message, source } from '../src/mocks/fixtures'
import { server } from '../src/mocks/server'
import type { History } from '../src/shared/contracts'
import { emitUpdate, renderApp } from './render'

let data: History
beforeEach(() => {
  data = { conversation: conversation(), items: [message()], has_more: false }
  server.use(
    http.get('/api/v1/conversations', () =>
      HttpResponse.json({ total: 1, items: [data.conversation] }),
    ),
    http.post('/api/v1/conversations', () => HttpResponse.json(data.conversation)),
    http.get('/api/v1/conversations/12/messages', () => HttpResponse.json(data)),
  )
})

test('пример открывает переписку, ответ поступает через SSE, источники открываются напрямую', async () => {
  const user = userEvent.setup()
  let text = ''
  server.use(
    http.post('/api/v1/conversations/12/messages', async ({ request }) => {
      text = ((await request.json()) as { text: string }).text
      data.conversation.stage = 'searching'
      return HttpResponse.json({ ok: true })
    }),
  )
  renderApp()
  await user.click(await screen.findByRole('button', { name: 'Как узнать свой ИНН?' }))
  expect(await screen.findByText('Ищу информацию в официальных источниках…')).toBeVisible()
  expect(text).toBe('Как узнать свой ИНН?')
  data.conversation.stage = null
  data.items.push(
    message({ id: 2, role: 'agent', text: 'Откройте **сервис**.', sources: [source] }),
  )
  act(emitUpdate)
  const link = await screen.findByRole('link', { name: source.title })
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('href', source.url)
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  expect(await screen.findByText('сервис')).toBeVisible()
})

test('после сетевой ошибки сохраняет текст и ключ отправки', async () => {
  const user = userEvent.setup()
  const keys: string[] = []
  server.use(
    http.post('/api/v1/conversations/12/messages', ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key')!)
      return keys.length === 1 ? HttpResponse.error() : HttpResponse.json({ ok: true })
    }),
  )
  renderApp('/chat/12')
  await screen.findByText('Чат с помощником')
  const field = screen.getByRole('textbox', { name: 'Ваш вопрос' })
  await user.type(field, 'Мой вопрос{Enter}')
  expect(await screen.findByRole('alert')).toHaveTextContent('Нет связи')
  expect(field).toHaveValue('Мой вопрос')
  await user.click(screen.getByRole('button', { name: 'Повторить' }))
  await waitFor(() => expect(field).toHaveValue(''))
  expect(keys).toEqual([keys[0], keys[0]])
})

test('уточнения доступны по независимой задаче во время ожидания', async () => {
  const user = userEvent.setup()
  data.conversation.status = 'waiting'
  data.items.push(
    message({ id: 2, role: 'agent', text: 'Кто учился?', choices: ['За себя', 'За ребёнка'] }),
  )
  let body: unknown
  server.use(
    http.post('/api/v1/conversations/12/messages', async ({ request }) => {
      body = await request.json()
      return HttpResponse.json({ ok: true })
    }),
  )
  renderApp('/chat/12')
  await user.click(await screen.findByRole('button', { name: 'За себя' }))
  await waitFor(() => expect(body).toEqual({ text: 'За себя' }))
  expect(screen.getByText('Ожидает оператора · № 1')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Позвать оператора' })).toBeNull()
})

test('разделяет черновики чатов и отклоняет опасные ссылки и картинки', async () => {
  const user = userEvent.setup()
  data.items.push(
    message({
      id: 2,
      role: 'agent',
      text: '[ссылка](javascript:alert) ![опасно](https://bad.example/x)',
      sources: [{ ...source, url: 'https://www.nalog.ru.bad.example/' }],
    }),
  )
  renderApp('/chat/12')
  expect(await screen.findByText('ссылка')).toBeVisible()
  expect(screen.queryByRole('link', { name: 'ссылка' })).toBeNull()
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.queryByText(source.title)).toBeNull()
  await user.type(screen.getByLabelText('Ваш вопрос'), 'Черновик')
  await user.click(screen.getByText('Новый диалог'))
  expect(screen.getByLabelText('Ваш вопрос')).toHaveValue('')
  await user.click(await screen.findByRole('link', { name: /Как узнать ИНН/ }))
  expect(screen.getByLabelText('Ваш вопрос')).toHaveValue('Черновик')
})

test('останавливает генерацию и не отправляет черновик вместо команды отмены', async () => {
  data.conversation.stage = 'verifying'
  const user = userEvent.setup()
  let cancelled = 0
  server.use(
    http.post('/api/v1/conversations/12/cancel', () => {
      cancelled++
      data.conversation.stage = null
      data.items.push(message({ id: 3, role: 'system', text: 'Подготовка ответа остановлена.' }))
      return HttpResponse.json({ ok: true })
    }),
  )
  renderApp('/chat/12')
  await screen.findByText('Проверяю ответ…')
  await user.type(screen.getByLabelText('Ваш вопрос'), 'Новый текст{Enter}')
  expect(cancelled).toBe(0)
  await user.click(screen.getByLabelText('Остановить'))
  await screen.findByText('Подготовка ответа остановлена.')
  expect(cancelled).toBe(1)
  expect(screen.getByLabelText('Ваш вопрос')).toHaveValue('Новый текст')
})

test('показывает статус передачи только после проверки серверной истории', async () => {
  const user = userEvent.setup()
  let requests = 0
  server.use(
    http.post('/api/v1/conversations/12/handoff', () => {
      requests++
      return HttpResponse.error()
    }),
  )
  renderApp('/chat/12')
  await screen.findByText('Чат с помощником')
  await user.click(screen.getByLabelText('Позвать оператора'))
  await screen.findByRole('alert')
  const official = screen.getByRole('link', { name: 'Связаться с ФНС' })
  expect(official).toHaveAttribute('target', '_blank')
  expect(official).toHaveAttribute('href', 'https://www.nalog.gov.ru/rn77/service/obr_fts/')
  expect(screen.queryByText(/Ожидает оператора · №/)).toBeNull()
  data.conversation.status = 'waiting'
  await user.click(screen.getByText('Проверить статус'))
  expect(await screen.findByText('Ожидает оператора · № 1')).toBeVisible()
  expect(requests).toBe(1)
  expect(screen.queryByRole('alert')).toBeNull()
})

test('открывает предыдущую страницу истории по идентификатору старейшего сообщения', async () => {
  const user = userEvent.setup()
  data.items = [message({ id: 100 })]
  data.has_more = true
  server.use(
    http.get('/api/v1/conversations/12/messages', ({ request }) => {
      if (new URL(request.url).searchParams.get('before') === '100')
        return HttpResponse.json({
          conversation: data.conversation,
          items: [message({ text: 'Ранний вопрос' })],
          has_more: false,
        })
      return HttpResponse.json(data)
    }),
  )
  renderApp('/chat/12')
  await user.click(await screen.findByText('Ранние сообщения'))
  expect(await screen.findByText('Ранний вопрос')).toBeVisible()
  expect(screen.getByText('Как узнать свой ИНН?')).toBeVisible()
  expect(screen.queryByText('Ранние сообщения')).toBeNull()
})

test('при подготовке базы знаний виден прогресс и доступна передача оператору', async () => {
  const user = userEvent.setup()
  server.use(
    http.post('/api/v1/conversations/12/handoff', () => {
      data.conversation.status = 'waiting'
      return HttpResponse.json({ ok: true })
    }),
  )
  renderApp('/', null, { state: 'indexing', detail: 'Подготовлено векторов — 12 из 30' })
  expect(await screen.findByText(/Подготовлено векторов — 12 из 30/)).toBeVisible()
  expect(screen.getByText(/автоматические ответы станут доступны/)).toBeVisible()
  await user.click(screen.getByLabelText('Позвать оператора'))
  expect(await screen.findByText('Ожидает оператора · № 1')).toBeVisible()
})

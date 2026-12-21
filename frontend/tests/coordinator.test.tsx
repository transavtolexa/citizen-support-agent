import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'
import { server } from '../src/mocks/server'
import { renderApp } from './render'

const base = '/api/research'
const user = { role: 'coordinator', run: null, name: null }
const trial = {
  name: 'pilot',
  split: 'dev',
  spec: { demo: true },
  total: 2,
  participants: [],
  ready: [],
  disputed: 0,
  invalid_audits: 0,
}

test('отдельный вход и выход координатора с защитным заголовком', async () => {
  const actions: string[] = []
  server.use(
    http.get(base + '/session', () => HttpResponse.json({ ...user, role: null })),
    http.post(base + '/login', ({ request }) => {
      actions.push(request.headers.get('X-Research')!)
      return HttpResponse.json(user)
    }),
    http.get(base + '/runs', () => HttpResponse.json([])),
    http.post(base + '/logout', ({ request }) => {
      actions.push(request.headers.get('X-Research')!)
      return HttpResponse.json({ ok: true })
    }),
  )
  const a = userEvent.setup()
  renderApp('/research')
  await a.type(await screen.findByLabelText('Код доступа'), 'example{Enter}')
  expect(await screen.findByText('Создать эксперимент')).toBeVisible()
  expect(screen.queryByText('Новый диалог')).toBeNull()
  await a.click(screen.getByLabelText('Выйти'))
  expect(await screen.findByLabelText('Код доступа')).toHaveValue('')
  expect(screen.queryByText('Создать эксперимент')).toBeNull()
  expect(actions).toEqual(['1', '1'])
})

test('платный запрос возможен только после ввода лимита и отдельного подтверждения', async () => {
  const mode = { status: 'ready', processed: 0, total: 2, estimate_rub: 5, metrics: null }
  const status = {
    enabled: true,
    reason: null,
    price_date: '2026',
    rates: [1, 2, 3],
    remaining_rub: 10,
    modes: { chat: mode, agent: mode },
  }
  const calls: unknown[] = []
  server.use(
    http.get(base + '/session', () => HttpResponse.json(user)),
    http.get(base + '/runs', () => HttpResponse.json([trial])),
    http.get(base + '/runs/pilot/auto', () => HttpResponse.json(status)),
    http.post(base + '/runs/pilot/auto', async ({ request }) => {
      calls.push(await request.json())
      return HttpResponse.json(status)
    }),
  )
  renderApp('/research')
  const a = userEvent.setup()
  await a.click(await screen.findByText('Автоматизация'))
  const card = within((await screen.findByText('Обычный чат')).closest('section')!)
  const launch = card.getByText('Запустить')
  const limit = card.getByLabelText('Лимит на запуск, ₽')
  expect(launch).toBeDisabled()
  await a.type(limit, '11')
  expect(launch).toBeDisabled()
  await a.clear(limit)
  await a.type(limit, '8')
  await a.click(launch)
  expect(screen.getByRole('dialog')).toHaveTextContent('Оценка — 5 ₽. Лимит — 8 ₽')
  await a.click(screen.getByText('Отмена'))
  expect(calls).toEqual([])
  await a.click(launch)
  await a.click(screen.getByText('Подтверждаю запуск'))
  await waitFor(() => expect(calls).toEqual([{ mode: 'chat', confirmed: true, limit_rub: 8 }]))
})

test('итоговый отчёт отличает ноль от отсутствующих данных', async () => {
  server.use(
    http.get(base + '/session', () => HttpResponse.json(user)),
    http.get(base + '/runs', () => HttpResponse.json([{ ...trial, ready: ['report'] }])),
    http.get(base + '/runs/pilot/export/report.json', () =>
      HttpResponse.json({
        metrics: {
          manual: { all: { accuracy: { value: 0, denominator: 2 }, operator_minutes: null } },
        },
      }),
    ),
  )
  renderApp('/research')
  const a = userEvent.setup()
  await a.click(await screen.findByText('Результаты'))
  expect(await screen.findByText('—')).toBeVisible()
  expect(screen.getByText(/0\s*%/)).toBeVisible()
  expect(screen.getByText('n = 2')).toBeVisible()
})

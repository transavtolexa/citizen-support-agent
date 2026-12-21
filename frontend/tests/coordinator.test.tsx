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
  const card = within(
    (await screen.findByRole('heading', { name: 'Обычный чат' })).closest('section')!,
  )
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

function interrupted(split: 'dev' | 'control', remaining_rub = 80) {
  const chat = {
    status: 'incomplete',
    resumable: true,
    processed: 4,
    total: 36,
    estimate_rub: 2,
    metrics: split === 'control' ? { accuracy: 0.5 } : null,
  }
  const status = {
    enabled: true,
    reason: null,
    price_date: '2026',
    rates: [1, 2, 3],
    remaining_rub,
    modes: { chat, agent: { ...chat, estimate_rub: 5, resumable: false } },
  }
  const calls: unknown[] = []
  server.use(
    http.get(base + '/session', () => HttpResponse.json(user)),
    http.get(base + '/runs', () => HttpResponse.json([{ ...trial, split, spec: { demo: false } }])),
    http.get(base + '/runs/pilot/auto', () => HttpResponse.json(status)),
    http.post(base + '/runs/pilot/auto', async ({ request }) => {
      calls.push(await request.json())
      return HttpResponse.json({
        ...status,
        modes: { ...status.modes, chat: { ...chat, status: 'running' } },
      })
    }),
  )
  renderApp('/research')
  return { calls, a: userEvent.setup() }
}

test('обработанные обращения не запускаются повторно, продолжение требует нового лимита и согласия', async () => {
  const { a, calls } = interrupted('dev', 100)
  await a.click(await screen.findByText('Автоматизация'))
  const card = within(
    (await screen.findByRole('heading', { name: 'Обычный чат' })).closest('section')!,
  )
  const limit = card.getByLabelText('Новый лимит на продолжение, ₽')
  const resume = card.getByText('Продолжить')
  expect(resume).toBeDisabled()
  await a.type(limit, '81')
  expect(resume).toBeDisabled()
  await a.clear(limit)
  await a.type(limit, '6')
  await a.click(resume)
  const dialog = screen.getByRole('dialog')
  expect(dialog).toHaveTextContent('Уже обработано 4 из 36')
  expect(dialog).toHaveTextContent('Предыдущий резерв сохраняется')
  await a.click(screen.getByText('Отмена'))
  expect(calls).toHaveLength(0)
  expect(screen.getAllByText('Продолжить')).toHaveLength(1)
  await a.click(resume)
  await a.click(screen.getByText('Подтверждаю продолжение'))
  expect(await screen.findByText('Выполняется')).toBeVisible()
  expect(calls).toEqual([
    { mode: 'chat', confirmed: true, resume: true, processed: 4, limit_rub: 6 },
  ])
})

test('на контроле до отчёта запрещены продолжение, предварительные показатели и выгрузка CSV', async () => {
  const { a, calls } = interrupted('control')
  await a.click(await screen.findByText('Автоматизация'))
  expect(await screen.findByText(/Метрики контрольной выборки/)).toBeVisible()
  expect(screen.queryByText('Продолжить')).toBeNull()
  expect(screen.queryByText('Предварительные автоматические метрики')).toBeNull()
  expect(screen.queryByText('Таблица CSV')).toBeNull()
  expect(calls).toHaveLength(0)
})

test('для контроля остаток должен покрывать оба оставшихся режима и резерв', async () => {
  const fresh = { status: 'ready', processed: 0, total: 300, estimate_rub: 25, metrics: null }
  const status = {
    enabled: true,
    reason: null,
    price_date: '2026',
    rates: [1, 2, 3],
    remaining_rub: 52,
    modes: { chat: fresh, agent: fresh },
  }
  server.use(
    http.get(base + '/session', () => HttpResponse.json(user)),
    http.get(base + '/runs', () =>
      HttpResponse.json([{ ...trial, split: 'control', spec: { demo: false } }]),
    ),
    http.get(base + '/runs/pilot/auto', () => HttpResponse.json(status)),
  )
  renderApp('/research')
  await userEvent.setup().click(await screen.findByText('Автоматизация'))
  expect(await screen.findByText(/требуется не менее 53 ₽/)).toBeVisible()
  for (const field of screen.getAllByLabelText('Лимит на запуск, ₽')) expect(field).toBeDisabled()
})

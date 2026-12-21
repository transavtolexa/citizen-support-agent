import { screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, test } from 'vitest'
import { server } from '../src/mocks/server'
import { renderApp } from './render'

const path = '/api/research/usability'
const empty = { observations: [], all: { n: 0 }, groups: {} }
beforeEach(() => {
  server.use(
    http.get('/api/research/session', () =>
      HttpResponse.json({ role: 'coordinator', name: null, run: null }),
    ),
    http.get('/api/research/runs', () => HttpResponse.json([])),
    http.get(path, () => HttpResponse.json(empty)),
  )
})

test('запись требует подтверждения и принимает отсутствие оценки удобства', async () => {
  const calls: unknown[] = []
  server.use(
    http.post(path, async ({ request }) => {
      const body = await request.json()
      calls.push(body)
      return HttpResponse.json({
        observations: [body],
        all: {
          n: 1,
          sessions: 1,
          successes: 0,
          success_rate: 0,
          mean_seconds: 7,
          mean_ease: null,
          rated: 0,
        },
        groups: {},
      })
    }),
  )
  const a = userEvent.setup()
  renderApp('/research')
  await a.click(await screen.findByRole('button', { name: 'Пользовательские испытания' }))
  await a.selectOptions(await screen.findByLabelText('Роль участника'), 'operator')
  await a.selectOptions(screen.getByLabelText('Устройство'), 'desktop')
  expect(screen.queryByRole('option', { name: 'Позвать оператора' })).toBeNull()
  await a.selectOptions(screen.getByLabelText('Сценарий'), 'verify')
  await a.selectOptions(screen.getByLabelText('Результат'), 'assisted')
  await a.type(screen.getByLabelText('Время, с'), '7')
  await a.click(screen.getByText('Сохранить наблюдение'))
  expect(calls).toHaveLength(0)
  await a.click(screen.getAllByLabelText(/Участники согласились/)[0]!)
  await a.click(screen.getByText('Сохранить наблюдение'))
  await screen.findByText('Наблюдение сохранено')
  expect(calls).toEqual([
    {
      session: expect.stringMatching(/^S-[A-F0-9]{8}$/),
      role: 'operator',
      device: 'desktop',
      task: 'verify',
      outcome: 'assisted',
      ease: null,
      seconds: 7,
    },
  ])
  expect(screen.getByLabelText('Роль участника')).toBeDisabled()
  expect(screen.queryByRole('option', { name: 'Проверить основания ответа' })).toBeNull()
  await a.click(screen.getByText('Новый участник'))
  expect(screen.getByLabelText('Роль участника')).toHaveValue('')
  expect(screen.getAllByLabelText(/Участники согласились/)[0]).not.toBeChecked()
})

test('координатор получает сводку без создания эксперимента и экспортирует CSV', async () => {
  const totals = {
    n: 1,
    sessions: 1,
    successes: 1,
    success_rate: 1,
    mean_seconds: 8,
    mean_ease: 4,
    rated: 1,
  }
  server.use(
    http.get(path, () =>
      HttpResponse.json({ observations: [], all: totals, groups: { ask: totals } }),
    ),
  )
  const a = userEvent.setup()
  renderApp('/research')
  await a.click(await screen.findByRole('button', { name: 'Пользовательские испытания' }))
  expect(await screen.findByRole('rowheader', { name: 'Задать вопрос' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Экспорт CSV' })).toHaveAttribute('href', path + '.csv')
  expect(screen.queryByText('Создать эксперимент')).toBeNull()
})

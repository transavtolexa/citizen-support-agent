import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, test } from 'vitest'
import { server } from '../src/mocks/server'
import { renderApp } from './render'
import { type Role } from '../src/features/research/api'
import { type Item } from '../src/features/research/work'
import { item, materials, reference, review } from './researchFixtures'

const root = '/api/research'
function start(role: Role, current: Item) {
  const calls: unknown[] = []
  server.use(
    http.get(root + '/session', () => HttpResponse.json({ role, run: 'sample', name: 'tester' })),
    http.get(root + '/materials', () => HttpResponse.json(materials)),
    http.get(root + '/work', () => HttpResponse.json({ current, done: 0, total: 1 })),
    http.post(root + '/submit', async ({ request }) => {
      calls.push(await request.json())
      return HttpResponse.json({ current: null, done: 1, total: 1 })
    }),
  )
  renderApp('/research')
  return { a: userEvent.setup(), calls }
}

test('ручной участник видит только своё задание и сохраняет незавершённые задачи на перерыв', async () => {
  let state = item
  server.use(
    http.post(root + '/save', async ({ request }) => {
      state = { ...state, ...((await request.json()) as object) }
      return HttpResponse.json({ active: 7 })
    }),
    http.post(root + '/next', () =>
      HttpResponse.json({ current: { ...state, paused: false, active: 7 }, total: 1, done: 0 }),
    ),
  )
  const { a, calls } = start('manual', item)
  await a.type(await screen.findByLabelText('Суть задачи'), 'Текст черновика')
  expect(screen.queryByText(/Эталон/)).toBeNull()
  expect(screen.queryByText('Эксперименты')).toBeNull()
  await a.click(screen.getByText('Добавить задачу'))
  await a.click(screen.getByText('Перерыв'))
  await a.click(await screen.findByText('Продолжить'))
  expect((await screen.findAllByLabelText('Суть задачи'))[0]).toHaveValue('Текст черновика')
  expect(screen.getAllByLabelText('Суть задачи')).toHaveLength(2)
  expect(screen.getByText(/Активность на шаге/)).toHaveTextContent('7 с')
  expect(calls).toHaveLength(0)
})

test('аудит не отправляет замечание без комментария', async () => {
  const { a, calls } = start('audit', { ...item, user: undefined, reference })
  await screen.findByText('Проверка эталона')
  for (const answer of screen.getAllByLabelText('Да')) await a.click(answer)
  await a.click(screen.getAllByLabelText('Нет')[2]!)
  await a.click(screen.getByText('Сохранить результат'))
  expect(calls).toHaveLength(0)
  await a.type(screen.getByLabelText(/Комментарий/), 'Нет основания')
  await a.click(screen.getByText('Сохранить результат'))
  await waitFor(() =>
    expect(calls).toEqual([
      {
        id: 'a',
        classification: true,
        decisions: true,
        evidence: false,
        clarification: true,
        notes: 'Нет основания',
      },
    ]),
  )
})

test('слепая проверка связывает задачу с эталоном и оставляет неизвестное время пустым', async () => {
  const { a, calls } = start('review', review)
  await a.selectOptions(await screen.findByLabelText('Соответствие для эталона 1'), '4')
  expect(screen.queryByText(/Ручная обработка|Обычный чат|Агент/)).toBeNull()
  for (const answer of screen.getAllByLabelText('Да')) await a.click(answer)
  await a.selectOptions(screen.getByLabelText('Первый полезный ответ'), '1')
  await a.click(screen.getByText('Сохранить результат'))
  expect(await screen.findByText('Все задания выполнены')).toBeVisible()
  expect(calls).toEqual([
    {
      id: 'a',
      matches: [
        {
          goal: 1,
          task_id: 4,
          classification: true,
          correct: true,
          complete: true,
          supported: true,
          understandable: true,
          handoff: true,
          notes: null,
        },
      ],
      solved: true,
      specialist_seconds: null,
      useful_turn: 1,
      notes: null,
      disputed: false,
    },
  ])
})

test('независимый проверяющий не может запросить новый спор и повторно связать одну задачу', async () => {
  const { a } = start('review', {
    ...review,
    dispute: true,
    reference: { ...reference, tasks: [...reference.tasks, ...reference.tasks] },
  })
  await a.selectOptions(await screen.findByLabelText('Соответствие для эталона 1'), '4')
  expect(screen.getAllByRole('option', { name: '4. Пример задачи' })[1]).toBeDisabled()
  expect(screen.queryByLabelText(/Спорная оценка/)).toBeNull()
})

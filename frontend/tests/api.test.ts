import { http, HttpResponse } from 'msw'
import { test, expect } from 'vitest'
import { server } from '../src/mocks/server'
import { command, get, queryString } from '../src/shared/api'

test('сохраняет ключ команды при повторе после разрыва связи', async () => {
  const keys: string[] = []
  server.use(
    http.post('/api/v1/conversations', ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key')!)
      if (keys.length === 1) return HttpResponse.error()
      return HttpResponse.json({ id: 42 })
    }),
  )
  const key = crypto.randomUUID()
  const send = () => command('/conversations', {}, key)
  await expect(send()).rejects.toThrow()
  await expect(send()).resolves.toEqual({ id: 42 })
  expect(keys).toEqual([key, key])
})

test('показывает сообщение сервера при конфликте операторов', async () => {
  const route = '/operator/appeals/1/claim'
  server.use(
    http.post('/api/v1' + route, () => HttpResponse.json({ detail: 'Занято' }, { status: 409 })),
  )
  await expect(command(route)).rejects.toMatchObject({ status: 409, message: 'Занято' })
})

test('передаёт только активные фильтры, включая false и нулевое смещение', async () => {
  const query = queryString({
    q: '№ 20',
    priority: '',
    status: undefined,
    offset: 0,
    requires_human: 'false',
  })
  server.use(
    http.get('/api/v1/operator/appeals', ({ request }) =>
      HttpResponse.json(Object.fromEntries(new URL(request.url).searchParams)),
    ),
  )
  await expect(get('/operator/appeals' + query)).resolves.toEqual({
    q: '№ 20',
    offset: '0',
    requires_human: 'false',
  })
})

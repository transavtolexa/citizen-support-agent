import { fetchJson } from '../../shared/api'

export const prefix = '/api/research'
export const read = <T>(path: string, signal?: AbortSignal) =>
  fetchJson<T>(prefix + path, { signal, cache: 'no-store' }, 30000)

export const post = <T>(path: string, body: object = {}, keepalive = false) =>
  fetchJson<T>(
    prefix + path,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Research': '1' },
      body: JSON.stringify(body),
      keepalive,
      cache: 'no-store',
    },
    60000,
  )

export const roles = {
  manual: 'Ручная обработка',
  audit: 'Проверка разметки',
  review: 'Слепая проверка',
}
export type Role = keyof typeof roles
export type Identity = {
  role: Role | 'coordinator' | null
  name: string | null
  run: string | null
}
export const modes = { manual: 'Ручная обработка', chat: 'Обычный чат', agent: 'Агент' }
export type Mode = keyof typeof modes
export type Progress = { done: number; total: number }
export type Run = {
  name: string
  split: 'dev' | 'control'
  total: number
  spec: Record<string, unknown>
  participants: (Progress & { name: string; role: Role; revoked: boolean })[]
  ready: string[]
  files?: string[]
  disputed: number
  invalid_audits: number
}
export const runPath = (run: Run) => '/runs/' + encodeURIComponent(run.name)

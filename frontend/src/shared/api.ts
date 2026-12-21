export const apiPrefix = '/api/v1'

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

export function errorText(error: unknown) {
  return error instanceof ApiError
    ? error.message
    : 'Нет связи с сервисом. Проверьте подключение и повторите попытку.'
}

export function queryString(params: Record<string, string | number | undefined>) {
  const query = new URLSearchParams()
  for (const [k, v] of Object.entries(params))
    if (v !== undefined && v !== '') query.set(k, String(v))
  return query.size ? '?' + query.toString() : ''
}

export async function fetchJson<T>(url: string, init: RequestInit, timeoutMs = 15000): Promise<T> {
  const timeout = AbortSignal.timeout(timeoutMs)
  const response = await fetch(url, {
    ...init,
    credentials: 'same-origin',
    signal: init.signal ? AbortSignal.any([init.signal, timeout]) : timeout,
  })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    throw new ApiError(
      response.status,
      typeof body?.detail === 'string'
        ? body.detail
        : 'Не удалось выполнить запрос. Повторите попытку.',
    )
  }
  return response.json()
}

export const get = <T>(path: string, signal?: AbortSignal) =>
  fetchJson<T>(apiPrefix + path, { signal })

export function command<T = { ok: true }>(
  path: string,
  data: object = {},
  key: string = crypto.randomUUID(),
  method: 'POST' | 'PATCH' = 'POST',
) {
  return fetchJson<T>(apiPrefix + path, {
    method,
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
    body: JSON.stringify(data),
  })
}

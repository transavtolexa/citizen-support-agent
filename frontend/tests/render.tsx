import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { render } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { vi } from 'vitest'
import { App } from '../src/app/App'
import { useUI } from '../src/app/store'
import { server } from '../src/mocks/server'
import { session } from '../src/mocks/fixtures'

const events = new Set<EventSource>()
class Channel {
  constructor() {
    events.add(this as unknown as EventSource)
  }
  close() {
    events.delete(this as unknown as EventSource)
  }
}

export function emitUpdate() {
  events.forEach((channel) =>
    channel.onmessage?.(
      new MessageEvent('message', {
        data: JSON.stringify({
          type: 'message.completed',
          conversation_id: 12,
          appeal_id: 1,
        }),
      }),
    ),
  )
}

export function renderApp(
  url = '/',
  operator: string | null = null,
  knowledge = session.knowledge,
) {
  useUI.setState({ drafts: {}, lastChat: null })
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
  }))
  vi.stubGlobal('EventSource', Channel)
  server.use(
    http.get('/api/v1/session', () => HttpResponse.json({ ...session, operator, knowledge })),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[url]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

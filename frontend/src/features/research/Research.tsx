import { useState, useRef, useEffect, type RefObject } from 'react'
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useQueryClient,
  useMutation,
  QueryCache,
  MutationCache,
} from '@tanstack/react-query'
import { FlaskConical, LogOut, Moon, Sun } from 'lucide-react'
import { Mark } from '../../shared/Artwork'
import { useUI } from '../../app/store'
import { ApiError } from '../../shared/api'
import { Button, ErrorNote, Loading } from '../../shared/ui'
import { type Identity, read, post, roles } from './api'
import { Coordinator } from './Coordinator'
import { Participant } from './Participant'
import './research.css'

const key = ['research-session']
const tabId = crypto.randomUUID()
const signedOut: Identity = { role: null, name: null, run: null }

async function changeSession(client: QueryClient, identity: Identity) {
  await client.cancelQueries({ queryKey: key })
  client.setQueryData(key, identity)
  if (typeof BroadcastChannel !== 'undefined') {
    const channel = new BroadcastChannel('research-session')
    channel.postMessage(tabId)
    channel.close()
  }
}

function Login() {
  const client = useQueryClient()
  const login = useMutation({
    mutationFn: (password: string) => post<Identity>('/login', { password }),
    gcTime: 0,
    onSuccess: (data) => changeSession(client, data),
  })
  return (
    <div className="lab-center">
      <form
        className="lab-card lab-stack lab-login"
        onSubmit={(e) => {
          e.preventDefault()
          login.mutate(String(new FormData(e.currentTarget).get('code')).trim())
        }}
      >
        <div className="lab-symbol">
          <FlaskConical />
        </div>
        <h1>Вход в исследование</h1>
        <p>Введите код координатора или выданный вам код участника.</p>
        <label>
          Код доступа
          <input name="code" type="password" autoComplete="off" required maxLength={256} />
        </label>
        {login.error && <ErrorNote error={login.error} />}
        <Button variant="primary" disabled={login.isPending}>
          Войти
        </Button>
      </form>
    </div>
  )
}

function Private({
  identity,
  beforeExit,
}: {
  identity: Identity
  beforeExit: RefObject<(() => Promise<void>) | null>
}) {
  const outer = useQueryClient()
  // Separate, ephemeral query cache per identity. Never persist research data in the browser.
  const [scope] = useState(() => {
    const onError = (err: Error) => {
      if (err instanceof ApiError && [401, 403].includes(err.status)) {
        outer.setQueryData(key, signedOut)
        void outer.invalidateQueries({ queryKey: key })
      }
    }
    return new QueryClient({
      queryCache: new QueryCache({ onError }),
      mutationCache: new MutationCache({ onError }),
      defaultOptions: {
        queries: { retry: false, gcTime: 0, networkMode: 'always' },
        mutations: { retry: false, gcTime: 0, networkMode: 'always' },
      },
    })
  })
  return (
    <QueryClientProvider client={scope}>
      {identity.role === 'coordinator' ? (
        <Coordinator />
      ) : (
        identity.role && <Participant role={identity.role} beforeExit={beforeExit} />
      )}
    </QueryClientProvider>
  )
}

export default function Research() {
  const dark = useUI((s) => s.dark)
  const toggle = useUI((s) => s.switchTheme)
  const themeName = dark ? 'Светлая тема' : 'Тёмная тема'
  const client = useQueryClient()
  const session = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => read<Identity>('/session', signal),
    gcTime: 0,
    refetchInterval: 15000,
    refetchOnWindowFocus: 'always',
    retry: false,
  })
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return
    const channel = new BroadcastChannel('research-session')
    channel.onmessage = (event) => {
      if (event.data === tabId) return
      client.setQueryData(key, signedOut)
      void client.invalidateQueries({ queryKey: key })
    }
    return () => channel.close()
  }, [client])
  const beforeExit = useRef<(() => Promise<void>) | null>(null)
  const logout = useMutation({
    mutationFn: async () => {
      await beforeExit.current?.()
      return post('/logout')
    },
    onSuccess: () => changeSession(client, signedOut),
  })
  const identity = session.data
  return (
    <div className="panel research">
      <header>
        <div className="brand inline-flex items-center">
          <Mark />
          <span>
            Налоговый <b>помощник</b>
          </span>
        </div>
        <span className="tag lab-tag">Исследования</span>
        <span className="grow" />
        {identity?.role && (
          <strong className="lab-tag ellipsis">
            {identity.role === 'coordinator'
              ? 'Координатор'
              : roles[identity.role] + ' · ' + identity.name}
          </strong>
        )}
        <Button variant="icon" aria-label={themeName} title={themeName} onClick={toggle}>
          {dark ? <Sun /> : <Moon />}
        </Button>
        {identity?.role && (
          <Button
            variant="icon"
            aria-label="Выйти"
            title="Выйти"
            disabled={logout.isPending}
            onClick={() => logout.mutate()}
          >
            <LogOut />
          </Button>
        )}
      </header>
      <main>
        {logout.error && <ErrorNote error={logout.error} />}
        {session.error &&
          (session.error instanceof ApiError && session.error.status === 404 ? (
            <p className="note">Раздел исследований отключён</p>
          ) : session.error instanceof ApiError &&
            [500, 502, 503, 504].includes(session.error.status) ? (
            <div className="lab-card lab-stack">
              <h1>Раздел исследований недоступен</h1>
              <p>
                Проверьте, запущена ли служба исследований. Для входа нужен профиль Docker Compose
                research.
              </p>
              <Button variant="primary" onClick={() => void session.refetch()}>
                Повторить подключение
              </Button>
            </div>
          ) : (
            <ErrorNote error={session.error} retry={() => session.refetch()} />
          ))}
        {!identity ? (
          !session.error && <Loading />
        ) : identity.role ? (
          <Private key={JSON.stringify(identity)} identity={identity} beforeExit={beforeExit} />
        ) : (
          <Login />
        )}
      </main>
    </div>
  )
}

import { useLayoutEffect, lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useMatch, useParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import { Chat } from '../features/chat/Chat'
import { get } from '../shared/api'
import { Symbols } from '../shared/Artwork'
import type { Session } from '../shared/contracts'
import { ErrorNote, Loading } from '../shared/ui'
import { useUpdates } from '../shared/live'
import { useUI } from './store'

const Research = lazy(() => import('../features/research/Research'))
const Operator = lazy(() => import('../features/operator/Operator'))
function Citizen({ session }: { session: Session }) {
  const { chatId } = useParams()
  const id = chatId ? Number(chatId) : 0
  const reconnecting = useUpdates()
  if (!Number.isSafeInteger(id) || id < 0) return <Navigate replace to="/" />
  return <Chat key={id} session={session} id={id} reconnecting={reconnecting} />
}

export function App() {
  const dark = useUI((s) => s.dark)
  useLayoutEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
  }, [dark])
  if (useMatch('/research'))
    return (
      <Suspense fallback={<Loading />}>
        <Symbols />
        <Research />
      </Suspense>
    )
  return <Service />
}

function Service() {
  const session = useQuery({
    queryKey: ['session'],
    queryFn: () => get<Session>('/session'),
    staleTime: 30000,
    refetchInterval: ({ state }) => (state.data?.knowledge.state === 'ready' ? false : 5000),
  })
  if (!session.data)
    return (
      <div className="grid h-full place-items-center">
        {session.error ? (
          <ErrorNote error={session.error} retry={() => session.refetch()} />
        ) : (
          <Loading />
        )}
      </div>
    )
  return (
    <>
      <Symbols />
      <div className="panel">
        <Routes>
          <Route path="/" element={<Citizen session={session.data} />} />
          <Route path="/chat/:chatId" element={<Citizen session={session.data} />} />
          <Route
            path="/operator"
            element={
              <Suspense fallback={<Loading />}>
                <Operator session={session.data} />
              </Suspense>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>
    </>
  )
}

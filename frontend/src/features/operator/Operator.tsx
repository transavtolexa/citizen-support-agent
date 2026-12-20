import { useState, useEffect, type FormEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import type { Session } from '../../shared/contracts'
import { command } from '../../shared/api'
import { Button, ErrorNote } from '../../shared/ui'
import { Header } from '../../app/Header'
import { clearDrafts } from './drafts'
import { Workspace } from './Workspace'
import './operator.css'

export default function Operator({ session }: { session: Session }) {
  const client = useQueryClient()
  const [error, setError] = useState<Error | null>(null)
  const [pending, setPending] = useState(false)
  useEffect(() => {
    if (!session.operator) {
      clearDrafts()
      client.removeQueries({ queryKey: ['appeal'] })
      client.removeQueries({ queryKey: ['registry'] })
    }
  }, [client, session.operator])

  async function authenticate(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    if (pending) return
    setPending(true)
    setError(null)
    try {
      const data = event ? Object.fromEntries(new FormData(event.currentTarget)) : {}
      const next = await command<Session>(event ? '/operator/login' : '/operator/logout', data)
      client.setQueryData(['session'], next)
    } catch (cause) {
      setError(cause instanceof Error ? cause : new Error())
    } finally {
      setPending(false)
    }
  }
  return (
    <>
      <Header operator session={session} onLogout={() => void authenticate()} />
      {error && <ErrorNote error={error} />}
      {session.operator ? (
        <Workspace />
      ) : (
        <main className="login">
          <form onSubmit={authenticate}>
            <ShieldCheck />
            <h1>Кабинет оператора</h1>
            <p>Ваше имя будет видно гражданину после подключения к диалогу.</p>
            <label>
              Имя
              <input
                name="name"
                pattern="[a-zA-Zа-яА-ЯёЁ \-]+"
                title="Используйте буквы, пробелы и дефис"
                minLength={2}
                maxLength={40}
                autoComplete="username"
                required
              />
            </label>
            <label>
              Пароль
              <input
                name="password"
                type="password"
                maxLength={128}
                autoComplete="current-password"
                required
              />
            </label>
            <Button type="submit" variant="primary" disabled={pending}>
              {pending ? 'Вход…' : 'Войти'}
            </Button>
            <small>Для локального стенда получите пароль в терминале проекта.</small>
            <code>docker compose exec api cat /run/citizen/operator_password</code>
          </form>
        </main>
      )}
    </>
  )
}

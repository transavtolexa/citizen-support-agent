import { useState } from 'react'
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { Message } from '../../shared/contracts'
import { command } from '../../shared/api'
import { Button, ErrorNote } from '../../shared/ui'

type Props = {
  message: Message
  conversationId: number
  canContinue: boolean
  followUp: (text: string) => void
}

export function Feedback({ message, conversationId, canContinue, followUp }: Props) {
  const [form, setForm] = useState(false)
  const [reason, setReason] = useState('')
  const client = useQueryClient()
  const vote = useMutation({
    mutationFn: ({ helpful, reason }: { helpful: boolean; reason?: string }) =>
      command('/messages/' + message.id + '/feedback', { helpful, reason }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['history', conversationId] })
      setForm(false)
    },
  })
  return (
    <>
      <div className="vote">
        <Button
          variant="link"
          aria-pressed={message.helpful === true}
          disabled={vote.isPending}
          onClick={() => vote.mutate({ helpful: true })}
        >
          <ThumbsUp />
          Помогло
        </Button>
        <Button
          variant="link"
          aria-pressed={message.helpful === false}
          disabled={vote.isPending}
          onClick={() => setForm(!form)}
        >
          <ThumbsDown />
          Не помогло
        </Button>
      </div>
      {form && (
        <form
          className="feedback"
          onSubmit={(e) => {
            e.preventDefault()
            vote.mutate({ helpful: false, reason: reason.trim() })
          }}
        >
          <label>
            Что не получилось?
            <textarea
              maxLength={500}
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Можно оставить пустым"
            />
          </label>
          <Button size="sm" type="submit" disabled={vote.isPending}>
            Отправить отзыв
          </Button>
        </form>
      )}
      {vote.error && <ErrorNote error={vote.error} />}
      {!form && message.helpful === false && canContinue && (
        <Button
          variant="link"
          onClick={() => followUp(('Рекомендация не помогла. ' + reason).trim())}
        >
          Продолжить разбор
        </Button>
      )}
    </>
  )
}

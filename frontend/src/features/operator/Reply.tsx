import { X } from 'lucide-react'
import { Composer } from '../../shared/Composer'
import { ErrorNote } from '../../shared/ui'
import { changeReply, useReply } from './drafts'
import { useChange } from './useCard'

export function Reply({ id }: { id: number }) {
  const { text, sources } = useReply(id)
  const { submit, error, pending } = useChange(id)
  function send() {
    submit('messages', { text: text.trim(), source_ids: sources.map((s) => s.source_id) }, () => {
      changeReply(id, { text: '', sources: [] })
    })
  }
  return (
    <>
      {error && <ErrorNote error={error} />}
      {sources.length > 0 && (
        <div className="reply-sources">
          <small>К ответу будут добавлены ссылки</small>
          {sources.map((source) => (
            <button
              key={source.source_id}
              className="tag"
              aria-label={'Убрать источник ' + source.title}
              disabled={pending}
              onClick={() =>
                changeReply(id, {
                  sources: sources.filter((s) => s.source_id !== source.source_id),
                })
              }
            >
              <span className="ellipsis">{source.title}</span>
              <X />
            </button>
          ))}
        </div>
      )}
      <Composer
        operator
        placeholder="Напишите ответ"
        value={text}
        onChange={(value) => changeReply(id, { text: value })}
        onSend={send}
        disabled={pending}
      />
    </>
  )
}

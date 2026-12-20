import { useState } from 'react'
import { Button, ErrorNote } from '../../shared/ui'
import { Sources } from '../../shared/Sources'
import type { Task, TaskEdit } from '../../shared/contracts'
import {
  categories,
  priorities,
  recipients,
  recipientName,
  decisions,
  readiness,
  topics,
} from './labels'
import { Select } from './Select'
import { useChange } from './useCard'
import { insertDraft, useEdit } from './drafts'

type Props = {
  id: number
  position: number
  task: Task
  editable: boolean
  showChat: () => void
}

function Original({ task }: { task: Task }) {
  const source = task.original
  if (!source) return null
  return (
    <div className="why">
      <b>Исходное решение помощника</b>
      <p>
        {categories[source.category]} ·{' '}
        {topics[source.category]?.sub[source.subcategory] ?? source.subcategory}
      </p>
      <p>
        {priorities[source.priority]} · {recipientName(source.recipient)}
      </p>
      <p>{source.priority_reason}</p>
      {source.draft.text && <p className="whitespace-pre-line">{source.draft.text}</p>}
    </div>
  )
}

export function TaskCard({ id, position, task, editable, showChat }: Props) {
  const { edit, setEdit } = useEdit(id + ':' + task.task_id)
  const { submit, error, pending, saved } = useChange(id)
  const [tooLong, setTooLong] = useState(false)
  const readonly = !editable || pending
  const value: TaskEdit = (editable && edit) || {
    category: task.category,
    subcategory: task.subcategory,
    priority: task.priority,
    recipient: task.recipient,
    working_draft: task.working_draft ?? task.draft.text ?? '',
  }
  const topic = topics[value.category]
  function update(patch: Partial<TaskEdit>) {
    setEdit({ ...value, ...patch })
    setTooLong(false)
  }
  function changeCategory(category: string) {
    const target = topics[category]
    if (target)
      update({ category, recipient: target.recipient, subcategory: Object.keys(target.sub)[0] })
  }
  const text = value.working_draft?.trim() ?? ''
  function insert() {
    if (!insertDraft(id, text, task.draft.sources)) {
      setTooLong(true)
      return
    }
    showChat()
  }
  return (
    <article className="task">
      <h3>
        {position}. {task.summary}
      </h3>
      <span className="tag">{decisions[task.decision]}</span>
      {task.requires_human && <span className="tag">Нужен человек</span>}
      {task.escalation_reason && (
        <div className="why">
          <b>Причина передачи</b>
          {task.escalation_reason}
        </div>
      )}
      {task.question && (
        <div className="why">
          <b>Что уточнить</b>
          {task.question}
        </div>
      )}
      <Select
        label="Категория"
        disabled={readonly}
        value={value.category}
        options={categories}
        change={changeCategory}
      />
      <Select
        label="Подтема"
        disabled={readonly}
        value={value.subcategory}
        options={topic?.sub ?? {}}
        change={(subcategory) => update({ subcategory })}
      />
      <Select
        label="Приоритет"
        disabled={readonly}
        value={value.priority}
        options={priorities}
        change={(priority) => update({ priority: priority as TaskEdit['priority'] })}
      />
      <small>{task.priority_reason}</small>
      <Select
        label="Адресат"
        disabled={readonly || !topic?.recipient}
        value={value.recipient ?? ''}
        options={topic?.recipient ? recipients : { '': 'Не назначен' }}
        change={(recipient) => update({ recipient })}
      />
      <h3 className="mt-4">Черновик ответа</h3>
      <small>
        {readiness[task.draft.status]}
        {task.draft.reason && ' · ' + task.draft.reason}
      </small>
      {(editable || text) && (
        <label>
          Рабочий текст
          <textarea
            maxLength={4000}
            rows={5}
            value={value.working_draft ?? ''}
            readOnly={readonly}
            onChange={(event) => update({ working_draft: event.target.value })}
            placeholder="Напишите свой текст"
          />
        </label>
      )}
      <Sources sources={task.draft.sources} showEvidence />
      {editable && (
        <>
          {error && <ErrorNote error={error} />}
          {saved && !edit && <small role="status">Изменения сохранены</small>}
          {edit && (
            <div className="row">
              <Button
                size="sm"
                variant="primary"
                disabled={pending}
                onClick={() => submit(`tasks/${task.task_id}`, value, () => setEdit())}
              >
                Сохранить
              </Button>
              <Button size="sm" disabled={pending} onClick={() => setEdit()}>
                Отменить правки
              </Button>
            </div>
          )}
          <Button disabled={!text || pending} onClick={insert}>
            Вставить в ответ
          </Button>
          {tooLong && (
            <div role="alert">Ответ длиннее 4 000 символов. Сократите текст перед вставкой.</div>
          )}
        </>
      )}
      <Original task={task} />
    </article>
  )
}

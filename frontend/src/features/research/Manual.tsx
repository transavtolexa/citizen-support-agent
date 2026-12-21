import { useMemo, useDeferredValue, useState } from 'react'
import { BookOpen, Plus, Search, Trash2 } from 'lucide-react'
import { Button } from '../../shared/ui'
import { officialUrl } from '../../shared/Sources'
import { categories, topics, priorities, recipients, decisions } from '../operator/labels'
import { Choice } from './common'
import { emptyTask, type Answer, type Item, type Materials } from './work'

export function Library({ materials }: { materials: Materials }) {
  const [query, search] = useState('')
  const [limit, show] = useState(15)
  const term = useDeferredValue(query).trim().toLowerCase()
  const found = useMemo(
    () =>
      term
        ? materials.documents.filter((doc) =>
            [doc.code, doc.title, doc.section, doc.excerpt].join(' ').toLowerCase().includes(term),
          )
        : materials.documents,
    [materials.documents, term],
  )
  return (
    <aside className="lab-card lab-stack lab-library" aria-label="Справочник">
      <h2>
        <BookOpen />
        Материалы ФНС
      </h2>
      <p>Используйте только зафиксированные фрагменты. Поиск по тексту выполняется в браузере.</p>
      <details>
        <summary>Правила обработки</summary>
        <p className="whitespace-pre-line">{materials.guide}</p>
      </details>
      <label className="relative">
        <input
          type="search"
          aria-label="Поиск по материалам"
          value={query}
          onChange={(e) => {
            search(e.target.value)
            show(15)
          }}
          placeholder="Слово или код документа"
        />
        <small className="row" role="status">
          <Search /> Фрагментов — {found.length}
        </small>
      </label>
      {!found.length && <p>Ничего не найдено. Попробуйте другое слово.</p>}
      {found.slice(0, limit).map((doc, i) => (
        <details key={doc.code + '-' + i + '-' + term}>
          <summary>
            <span>
              <small>
                {doc.code} · {doc.section}
              </small>
              <br />
              {doc.title}
            </span>
          </summary>
          <p className="whitespace-pre-line">{doc.excerpt}</p>
          {officialUrl(doc.url) && <small>{doc.url}</small>}
        </details>
      ))}
      {found.length > limit && (
        <Button type="button" onClick={() => show((n) => n + 15)}>
          Показать ещё
        </Button>
      )}
    </aside>
  )
}

const options = (items: Record<string, string>) => (
  <>
    <option value="" disabled>
      Выберите
    </option>
    {Object.entries(items).map(([k, v]) => (
      <option key={k} value={k}>
        {v}
      </option>
    ))}
  </>
)

function TaskFields({
  task,
  materials,
  canClarify,
  update,
}: {
  task: Answer
  materials: Materials
  canClarify: boolean
  update: (values: Partial<Answer>) => void
}) {
  const route = materials.routes[task.category]
  const docs = useMemo(
    () =>
      new Map(
        materials.documents
          .filter((d) => officialUrl(d.url))
          .map((d) => [d.url, d.code + ' · ' + d.title]),
      ),
    [materials],
  )
  const eligible = useMemo(
    () =>
      Object.fromEntries(Object.keys(materials.routes).map((key) => [key, categories[key] ?? key])),
    [materials],
  )
  const outside = task.category === 'OUT_OF_SCOPE'
  const clarification = task.decision === 'CLARIFY'
  return (
    <>
      <label>
        Суть задачи
        <input
          required
          value={task.summary}
          maxLength={500}
          onChange={(e) => update({ summary: e.target.value })}
        />
      </label>
      <div className="lab-grid">
        <Choice
          label="Категория"
          value={task.category}
          onChange={(category) => update({ category, subcategory: '', recipient: null })}
        >
          {options(eligible)}
        </Choice>
        <Choice
          label="Подтема"
          value={task.subcategory}
          disabled={!route}
          onChange={(subcategory) => update({ subcategory })}
        >
          {options(
            Object.fromEntries(
              (route?.subcategories ?? []).map((k) => [k, topics[task.category]?.sub[k] ?? k]),
            ),
          )}
        </Choice>
        <Choice
          label="Приоритет"
          value={task.priority}
          onChange={(priority) => update({ priority })}
        >
          {options(priorities)}
        </Choice>
        <Choice
          label="Адресат"
          value={task.recipient ?? ''}
          disabled={outside}
          onChange={(recipient) => update({ recipient })}
        >
          {outside ? <option value="">Не назначен</option> : options(recipients)}
        </Choice>
      </div>
      <label>
        Обоснование приоритета
        <input
          required
          value={task.priority_reason}
          maxLength={500}
          onChange={(e) => update({ priority_reason: e.target.value })}
        />
      </label>
      <Choice
        label="Решение"
        value={task.decision}
        onChange={(decision) => update({ decision, escalation_reason: null })}
      >
        <option value="" disabled>
          Выберите
        </option>
        {Object.entries(decisions).map(([value, label]) => (
          <option key={value} value={value} disabled={value === 'CLARIFY' && !canClarify}>
            {label} · {value}
          </option>
        ))}
      </Choice>
      {task.decision === 'ESCALATE' && (
        <label>
          Причина передачи
          <textarea
            required
            rows={2}
            maxLength={1000}
            value={task.escalation_reason ?? ''}
            onChange={(e) => update({ escalation_reason: e.target.value })}
          />
        </label>
      )}
      <label>
        {clarification ? 'Уточняющий вопрос' : 'Ответ гражданину'}
        <textarea
          rows={5}
          required
          value={task.reply}
          maxLength={4000}
          onChange={(e) => update({ reply: e.target.value })}
        />
      </label>
      <label>
        Официальный источник{task.decision === 'ANSWER' ? ' · обязателен' : ''}
        <select
          aria-label="Добавить источник"
          required={task.decision === 'ANSWER' && !task.sources.length}
          value=""
          onChange={(e) => update({ sources: [...task.sources, e.target.value] })}
        >
          <option value="" disabled>
            Добавить из материалов ФНС
          </option>
          {[...docs].map(([url, title]) => (
            <option key={url} value={url} disabled={task.sources.includes(url)}>
              {title}
            </option>
          ))}
        </select>
      </label>
      {task.sources.map((url) => (
        <div key={url} className="lab-row lab-callout">
          <div className="grow">
            {docs.get(url) ?? url}
            <br />
            <small>{url}</small>
          </div>
          <Button
            type="button"
            aria-label={'Удалить источник ' + url}
            variant="icon"
            onClick={() => update({ sources: task.sources.filter((s) => s !== url) })}
          >
            <Trash2 />
          </Button>
        </div>
      ))}
    </>
  )
}

export function Manual({
  item,
  materials,
  tasks,
  onChange,
}: {
  item: Item
  materials: Materials
  tasks: Answer[]
  onChange: (tasks: Answer[]) => void
}) {
  return (
    <>
      <section className="lab-card lab-stack">
        <h2>Обращение гражданина</h2>
        {item.turns.map((turn, i) => (
          <div className="lab-stack" key={i}>
            <div className="lab-callout whitespace-pre-line">{turn.user}</div>
            {turn.tasks.map((t) => (
              <p key={t.task_id} className="whitespace-pre-line">
                <b>Задача {t.task_id} · </b>
                {t.reply}
              </p>
            ))}
          </div>
        ))}
        <div className="lab-callout whitespace-pre-line">
          <small>Шаг {item.turns.length + 1} из 3</small>
          <br />
          {item.user}
        </div>
        <small>
          Выделите все самостоятельные задачи. Сохраните их номера и решения на последующих шагах.
        </small>
      </section>
      {tasks.map((task, i) => (
        <article key={task.task_id} className="lab-card lab-stack">
          <div className="lab-row">
            <h2 className="grow">Задача {task.task_id}</h2>
            {tasks.length > 1 &&
              !item.turns.at(-1)?.tasks.some((t) => t.task_id === task.task_id) && (
                <Button
                  type="button"
                  variant="icon"
                  aria-label={'Удалить задачу ' + task.task_id}
                  onClick={() => onChange(tasks.filter((t) => t !== task))}
                >
                  <Trash2 />
                </Button>
              )}
          </div>
          <TaskFields
            task={task}
            materials={materials}
            canClarify={item.turns.length < 2}
            update={(patch) => onChange(tasks.map((t, j) => (i === j ? { ...task, ...patch } : t)))}
          />
        </article>
      ))}
      {tasks.length < 8 && (
        <Button
          type="button"
          onClick={() =>
            onChange([...tasks, emptyTask(Math.max(...tasks.map((t) => t.task_id)) + 1)])
          }
        >
          <Plus />
          Добавить задачу
        </Button>
      )}
    </>
  )
}

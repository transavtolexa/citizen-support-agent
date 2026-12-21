import { useId } from 'react'
import { ListChecks, MessagesSquare } from 'lucide-react'
import { Choice } from './common'
import { categories, topics, decisions, priorities, recipientName } from '../operator/labels'
import { officialUrl } from '../../shared/Sources'
import type { Assessment, Goal, Answer, Item, Draft, Decision } from './work'
import type { Priority } from '../../shared/contracts'

const auditFields = {
  classification: 'Категории, подтемы и адресаты верны',
  decisions: 'Решения и приоритеты обоснованы',
  evidence: 'Факты и источники проверены',
  clarification: 'Сценарии уточнений корректны',
}
const reviewFields = {
  classification: 'Классификация верна',
  correct: 'Факты верны',
  complete: 'Все требования выполнены',
  supported: 'Источники достаточны и подтверждают ответ',
  understandable: 'Ответ понятен гражданину',
  handoff: 'Решение о передаче специалисту верно',
}

function Checks({
  fields,
  values,
  onChange,
}: {
  fields: Record<string, string>
  values: Assessment
  onChange: (values: Assessment) => void
}) {
  const id = useId()
  return (
    <div>
      {Object.entries(fields).map(([field, label]) => (
        <div key={field} className="lab-verdict" role="group" aria-label={label}>
          <span>{label}</span>
          <div className="lab-row">
            {[true, false].map((flag) => (
              <label key={String(flag)} className="lab-check">
                <input
                  type="radio"
                  name={id + field}
                  required
                  checked={values[field] === flag}
                  onChange={() => onChange({ ...values, [field]: flag })}
                />
                {flag ? 'Да' : 'Нет'}
              </label>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

function Route({ task }: { task: Goal | Answer }) {
  return (
    <div>
      <b>
        {categories[task.category] ?? task.category} ·{' '}
        {topics[task.category]?.sub[task.subcategory] ?? task.subcategory}
      </b>
      <p>
        Адресат — {recipientName(task.recipient)}. Приоритет —{' '}
        {priorities[task.priority as Priority]}.
      </p>
      <p>{task.priority_reason}</p>
      <p>
        {decisions[task.decision as Decision]}
        {task.escalation_reason && ' · ' + task.escalation_reason}
      </p>
    </div>
  )
}

function Requirement({ task, index }: { task: Goal; index: number }) {
  return (
    <div className="lab-callout lab-stack">
      <h3>
        Эталон {index + 1} · {task.intent}
      </h3>
      {task.initial_category && (
        <p>Исходная категория — {categories[task.initial_category] ?? task.initial_category}</p>
      )}
      <Route task={task} />
      {task.clarify.length > 0 && (
        <div>
          <b>Уточнения</b>
          {task.clarify.map((step, i) => (
            <p key={i}>
              {step.slot} · {step.reply}
            </p>
          ))}
        </div>
      )}
      <div>
        <b>Обязательные сведения</b>
        {task.facts.map((fact, i) => (
          <p key={i}>• {fact}</p>
        ))}
      </div>
      {Object.keys(task.evidence).length > 0 && (
        <div>
          <b>Основания</b>
          {Object.entries(task.evidence).map(([k, v]) => (
            <p key={k}>
              {k} · {v}
            </p>
          ))}
        </div>
      )}
    </div>
  )
}

function Transcript({ item }: { item: Item }) {
  return (
    <section className="lab-card lab-stack">
      <h2>
        <MessagesSquare />
        Обезличенный диалог
      </h2>
      {item.turns.map((turn, i) => (
        <div className="lab-stack" key={i}>
          <div className="lab-callout whitespace-pre-line">
            <small>Шаг {i + 1} · гражданин</small>
            <br />
            {turn.user}
          </div>
          {turn.tasks.map((task) => (
            <article key={task.task_id} className="lab-stack">
              <h3>
                Задача {task.task_id} · {task.summary}
              </h3>
              <Route task={task} />
              <p className="whitespace-pre-line">{task.reply}</p>
              {task.sources.map((link, index) =>
                officialUrl(link) ? (
                  <a key={index} href={link} target="_blank" rel="noopener noreferrer">
                    {link}
                  </a>
                ) : (
                  <small key={index}>{link}</small>
                ),
              )}
            </article>
          ))}
        </div>
      ))}
    </section>
  )
}

type Props = { item: Item; draft: Draft; update: (patch: Draft) => void }
function Notes({
  draft,
  update,
  required,
}: {
  draft: Draft
  update: (patch: Draft) => void
  required: boolean
}) {
  return (
    <label>
      Комментарий{required ? ' · обязателен' : ''}
      <textarea
        required={required}
        maxLength={2000}
        rows={3}
        placeholder="Укажите ошибки и обоснуйте оценку"
        value={draft.notes ?? ''}
        onChange={(e) => update({ notes: e.target.value })}
      />
    </label>
  )
}

export function Audit({ item, draft, update }: Props) {
  const checks = draft.checks ?? {}
  return (
    <>
      <section className="lab-card lab-stack">
        <h2>Исходное обращение</h2>
        <p className="whitespace-pre-line">{item.reference!.prompt}</p>
        {item.reference!.tasks.map((task, index) => (
          <Requirement key={index} task={task} index={index} />
        ))}
      </section>
      <section className="lab-card lab-stack">
        <h2>
          <ListChecks />
          Проверка эталона
        </h2>
        <p>
          Сверьте требования с материалами. Замечания остановят фиксацию разметки до их
          рассмотрения.
        </p>
        <Checks fields={auditFields} values={checks} onChange={(checks) => update({ checks })} />
        <Notes draft={draft} update={update} required={Object.values(checks).includes(false)} />
      </section>
    </>
  )
}

export function Review({ item, draft, update }: Props) {
  const matches = draft.matches!
  const tasks = new Map(
    item.turns.flatMap((turn) => turn.tasks.map((task) => [task.task_id, task.summary] as const)),
  )
  const escalated = item.turns.some((turn) => turn.tasks.some((t) => t.decision === 'ESCALATE'))
  return (
    <>
      {item.dispute && (
        <div className="lab-callout">
          Повторная независимая оценка. Выносите решение по исходным материалам.
        </div>
      )}
      <Transcript item={item} />
      {item.reference!.tasks.map((task, i) => {
        const selected = matches[i]!
        const change = (patch: Partial<typeof selected>) =>
          update({ matches: matches.map((m, j) => (j === i ? { ...m, ...patch } : m)) })
        return (
          <section key={i} className="lab-card lab-stack">
            <Requirement task={task} index={i} />
            <Choice
              label={'Соответствие для эталона ' + (i + 1)}
              value={selected.task === null ? '' : String(selected.task)}
              onChange={(value) => change({ task: Number(value), checks: {}, notes: '' })}
            >
              <option value="" disabled>
                Выберите задачу по смыслу
              </option>
              <option value="0">Задача пропущена</option>
              {[...tasks].map(([id, title]) => (
                <option
                  key={id}
                  value={id}
                  disabled={matches.some((m, k) => k !== i && m.task === id)}
                >
                  {id}. {title}
                </option>
              ))}
            </Choice>
            {!!selected.task && (
              <>
                <Checks
                  fields={reviewFields}
                  values={selected.checks}
                  onChange={(checks) => change({ checks })}
                />
                <label>
                  Комментарий к задаче
                  <textarea
                    maxLength={1500}
                    rows={2}
                    value={selected.notes}
                    onChange={(e) => change({ notes: e.target.value })}
                  />
                </label>
              </>
            )}
          </section>
        )
      })}
      <section className="lab-card lab-stack">
        <h2>
          <ListChecks />
          Итоговая оценка
        </h2>
        <Checks
          fields={{ solved: 'Обращение решено' }}
          values={draft.checks ?? {}}
          onChange={(checks) => update({ checks })}
        />
        <Choice
          label="Первый полезный ответ"
          value={draft.useful ?? ''}
          onChange={(useful) => update({ useful })}
        >
          <option value="" disabled>
            Выберите шаг
          </option>
          <option value="0">Нет полезного ответа</option>
          {item.turns.map((_, i) => (
            <option value={i + 1} key={i}>
              Шаг {i + 1}
            </option>
          ))}
        </Choice>
        {escalated && (
          <label>
            Время специалиста, с
            <input
              type="number"
              min="0"
              step="any"
              value={draft.specialist ?? ''}
              onChange={(e) => update({ specialist: e.target.value })}
            />
            <small>
              Укажите только измеренное время после передачи. Если измерений нет, оставьте поле
              пустым.
            </small>
          </label>
        )}
        {!item.dispute && (
          <label className="lab-check">
            <input
              type="checkbox"
              checked={!!draft.disputed}
              onChange={(e) => update({ disputed: e.target.checked })}
            />
            Спорная оценка, нужна независимая проверка
          </label>
        )}
        <Notes draft={draft} update={update} required={!!draft.disputed} />
      </section>
    </>
  )
}

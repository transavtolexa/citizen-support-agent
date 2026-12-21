import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ChartNoAxesCombined, Download, Play } from 'lucide-react'
import { Button, Confirm, ErrorNote, Loading } from '../../shared/ui'
import { type Run, type Mode, runPath, modes, read, post, prefix } from './api'
import { Completion } from './common'
import { categories } from '../operator/labels'

type AutoMode = Exclude<Mode, 'manual'>
type Metric = number | { value: number | null; denominator?: number } | null
type SetOfMetrics = Record<string, Metric> & {
  intervals_95?: Record<string, [number, number] | null>
}
type AutomaticRun = {
  enabled: boolean
  reason: string | null
  remaining_rub: number
  price_date: string
  rates: number[]
  modes: Record<
    AutoMode,
    {
      status: 'ready' | 'running' | 'done' | 'incomplete'
      resumable?: boolean
      processed: number
      total: number
      estimate_rub: number
      metrics: SetOfMetrics | null
    }
  >
}
const states = {
  ready: 'Готов к запуску',
  running: 'Выполняется',
  done: 'Завершён',
  incomplete: 'Не завершён',
}
const labels: Record<string, string> = {
  accuracy: 'Точность классификации',
  macro_f1: 'Macro-F1',
  micro_precision: 'Микроточность',
  micro_recall: 'Микрополнота',
  topic_accuracy: 'Точность подтем',
  decision_accuracy: 'Точность решений',
  decomposition_accuracy: 'Точность декомпозиции',
  task_precision: 'Точность выделения задач',
  source_support: 'Подтверждённость источниками',
  minutes_saved_per_appeal: 'Экономия на обращение, мин',
  median_seconds: 'Медианное время, с',
  single_recall_at_5: 'Recall@5 по одиночным задачам',
  single_precision_at_5: 'Precision@5 по одиночным задачам',
  single_mrr: 'MRR по одиночным задачам',
  precision: 'Точность (Precision)',
  recall: 'Полнота (Recall)',
  f1: 'F1',
  task_count_accuracy: 'Точность числа задач',
  compound_count_accuracy: 'Число задач совпало в составных обращениях',
  compound_total: 'Составные обращения',
  routing_tuple_accuracy: 'Совпали темы, адресаты, приоритеты и решения по задачам',
  task_accuracy: 'Точность по задачам',
  task_recall: 'Полнота выделения задач',
  compound_task_recall: 'Полнота составных обращений',
  priority_accuracy: 'Точность приоритета',
  recipient_accuracy: 'Точность адресата',
  automation: 'Автоматизация',
  correct_automation: 'Корректная автоматизация',
  automation_in_scope: 'Автоматизация по тематике',
  in_scope_total: 'Обращения по тематике',
  correct_automation_in_scope: 'Корректная автоматизация по тематике',
  mandatory_recall: 'Полнота обязательных передач',
  escalation_recall: 'Полнота обязательных передач',
  unnecessary_escalations: 'Необоснованные передачи',
  extra_handoffs: 'Лишние передачи',
  missed_urgent: 'Пропущенные срочные',
  urgent_total: 'Срочные обращения',
  missed_incidents: 'Инциденты без своевременной передачи',
  processing_seconds: 'Обработка всех шагов, с',
  without_duration: 'Без полного замера',
  mandatory_total: 'Обязательные передачи',
  single_retrieval_n: 'Одиночные вопросы для оценки поиска',
  timed: 'Обращения с полным замером',
  missed_escalations: 'Пропущенные передачи',
  handoffs: 'Передачи',
  answer_accuracy: 'Достоверность ответов',
  answer_completeness: 'Полнота ответов',
  understandable: 'Понятность',
  solved: 'Решаемость',
  'recall@5': 'Recall@5',
  'precision@5': 'Precision@5',
  mrr: 'MRR',
  first_useful_seconds: 'До первого полезного ответа, с',
  without_useful_response: 'Без полезного ответа',
  mean_seconds: 'Среднее время, с',
  operator_minutes: 'Трудозатраты, мин',
  rub_per_appeal: 'На обращение, ₽',
  cost_rub: 'Стоимость, ₽',
  errors: 'Ошибки',
  technical_errors: 'Технические ошибки',
  n: 'Обращения',
}
const absolute = new Set([
  'compound_total',
  'in_scope_total',
  'urgent_total',
  'n',
  'extra_handoffs',
  'errors',
  'mean_seconds',
  'median_seconds',
  'mandatory_total',
  'processing_seconds',
  'without_duration',
  'single_retrieval_n',
  'timed',
  'minutes_saved_per_appeal',
  'cost_rub',
  'missed_escalations',
  'handoffs',
  'first_useful_seconds',
  'without_useful_response',
  'operator_minutes',
  'rub_per_appeal',
])
const money = (value: number) => value.toLocaleString('ru-RU', { maximumFractionDigits: 4 }) + ' ₽'
function format(key: string, value: Metric | undefined) {
  const v = typeof value === 'number' ? value : value?.value
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toLocaleString('ru-RU', {
    style: absolute.has(key) ? 'decimal' : 'percent',
    maximumFractionDigits: absolute.has(key) ? 4 : 2,
  })
}
function Comparison({ data }: { data: Partial<Record<Mode, SetOfMetrics>> }) {
  const columns = (Object.keys(modes) as Mode[]).filter((m) => data[m])
  const keys = Object.keys(labels).filter((k) =>
    columns.some((m) => Object.hasOwn(data[m]!, k) && !Array.isArray(data[m]![k])),
  )
  if (!keys.length) return <p>Показателей пока нет.</p>
  return (
    <div className="lab-table">
      <table>
        <thead>
          <tr>
            <th>Метрика</th>
            {columns.map((m) => (
              <th key={m}>{modes[m]}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {keys.map((k) => (
            <tr key={k}>
              <th scope="row">{labels[k]}</th>
              {columns.map((m) => {
                const value = data[m]?.[k]
                const interval = data[m]?.intervals_95?.[k]
                return (
                  <td key={m}>
                    {format(k, value)}
                    {interval && (
                      <small>
                        95% ДИ · {format(k, interval[0])} – {format(k, interval[1])}
                      </small>
                    )}
                    {typeof value === 'object' && value?.denominator != null && (
                      <small> n = {value.denominator}</small>
                    )}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
const resumeNotice =
  'Обработанные обращения, включая ошибки, не повторяются. Предыдущий резерв сохраняется, лимит действует на продолжение.'

function Launch({
  state,
  run,
  mode,
  canSpend,
}: {
  state: AutomaticRun
  run: Run
  mode: AutoMode
  canSpend: boolean
}) {
  const [cap, setCap] = useState('')
  const item = state.modes[mode]
  const client = useQueryClient()
  const resume = run.split === 'dev' && item.status === 'incomplete' && item.resumable === true
  const send = useMutation({
    mutationFn: () =>
      post<AutomaticRun>(runPath(run) + '/auto', {
        mode,
        confirmed: true,
        limit_rub: Number(cap),
        ...(resume ? { resume: true, processed: item.processed } : {}),
      }),
    onError: () => client.invalidateQueries({ queryKey: ['auto', run.name] }),
    onSuccess: (data) => {
      client.setQueryData(['auto', run.name], data)
      setCap('')
    },
  })
  const enabled =
    canSpend &&
    (item.status === 'ready' || resume) &&
    !Object.values(state.modes).some((m) => m.status === 'running')
  const minimum = run.split === 'control' ? item.estimate_rub + 3 : 3
  const maximum = Math.min(state.remaining_rub, 80)
  const valid = Number(cap) >= minimum && Number(cap) <= maximum
  return (
    <section className="lab-card lab-stack">
      <div className="lab-row">
        <h2 className="grow">{modes[mode]}</h2>
        <span className="tag">
          {item.status === 'ready' && !canSpend ? 'Недоступно' : states[item.status]}
        </span>
      </div>
      <Completion done={item.processed} total={item.total} />
      <p>
        {resume ? 'Оценка оставшихся расходов' : 'Оценка стоимости'} —{' '}
        <b>{money(item.estimate_rub)}</b>
      </p>
      {item.status === 'incomplete' && (
        <div className="lab-warning" role="status">
          {resume
            ? resumeNotice
            : 'Запуск прерван. Для повтора создайте новый эксперимент с другим именем. Частичные результаты в отчёт не войдут.'}
        </div>
      )}
      {(item.status === 'ready' || resume) && (
        <>
          <label>
            {resume ? 'Новый лимит на продолжение, ₽' : 'Лимит на запуск, ₽'}
            <input
              type="number"
              placeholder={'От ' + money(minimum)}
              min={minimum}
              max={maximum}
              step="any"
              value={cap}
              onChange={(e) => setCap(e.target.value)}
              disabled={!enabled || send.isPending}
            />
          </label>
          {cap &&
            (!valid ? (
              <small>
                Введите сумму от {money(minimum)} до {money(maximum)}.
              </small>
            ) : (
              Number(cap) < item.estimate_rub && (
                <small>Лимит ниже оценки. Эксперимент может прерваться.</small>
              )
            ))}
          <Confirm
            key={[item.status, item.processed, item.estimate_rub, maximum, enabled].join(':')}
            title={resume ? 'Продолжить платный эксперимент?' : 'Запустить платный эксперимент?'}
            description={
              'Cloud.ru · ' +
              modes[mode] +
              '. Оценка — ' +
              money(item.estimate_rub) +
              '. Лимит — ' +
              money(Number(cap)) +
              '. Подтвердите списание в пределах этого лимита.' +
              (resume
                ? ' Уже обработано ' + item.processed + ' из ' + item.total + '. ' + resumeNotice
                : '')
            }
            confirm={resume ? 'Подтверждаю продолжение' : 'Подтверждаю запуск'}
            onConfirm={() => {
              if (enabled && valid && !send.isPending) send.mutate()
            }}
          >
            <Button variant="primary" disabled={!enabled || !valid || send.isPending}>
              <Play />
              {resume ? 'Продолжить' : 'Запустить'}
            </Button>
          </Confirm>
        </>
      )}
      {send.error && <ErrorNote error={send.error} />}
    </section>
  )
}

export function Automatic({ run }: { run: Run }) {
  const query = useQuery({
    queryKey: ['auto', run.name],
    queryFn: ({ signal }) => read<AutomaticRun>(runPath(run) + '/auto', signal),
    refetchInterval: ({ state }) =>
      Object.values(state.data?.modes ?? {}).some((m) => m.status === 'running') ? 3000 : 15000,
  })
  const state = query.data
  if (!state)
    return query.error ? (
      <ErrorNote error={query.error} retry={() => query.refetch()} />
    ) : (
      <Loading />
    )
  const { chat, agent } = state.modes
  const control = run.split === 'control'
  const hideMetrics = control && !run.ready.includes('report')
  const needed = Object.values(state.modes).reduce(
    (sum, m) => sum + (m.status === 'done' ? 0 : m.estimate_rub),
    3,
  )
  const canSpend = state.enabled && !query.error && (!control || state.remaining_rub >= needed)
  return (
    <>
      <div className="lab-card lab-stack">
        <h2>Бюджет Cloud.ru</h2>
        <p>
          Доступно <b>{money(state.remaining_rub)}</b>. Каждый запуск требует подтверждения и лимита
          от 3 до 80 ₽ в пределах остатка.
        </p>
        <small>
          Тарифы на {state.price_date}, ₽ за миллион токенов · ввод / вывод / эмбеддинги —{' '}
          {state.rates.join(' / ')}
        </small>
        <p>
          Оценка стоимости предварительная, по выборке разработки. Запуск остановится, если не
          получится зарезервировать до 2,40 ₽ за вызов GPT.
        </p>
        {control && needed > 3 && (
          <small>
            Для контроля нужен лимит не ниже оценки режима плюс 3 ₽ на резервирование. Для всех
            оставшихся режимов требуется не менее {money(needed)}.
          </small>
        )}
        {hideMetrics && (
          <p>
            Метрики контрольной выборки и выгрузка CSV станут доступны после слепой проверки и
            формирования отчёта.
          </p>
        )}
        {state.reason && <div className="lab-warning">{state.reason}</div>}
        {query.error && <ErrorNote error={query.error} retry={() => query.refetch()} />}
      </div>
      <div className="lab-grid">
        {(['chat', 'agent'] as const).map((mode) => (
          <Launch
            key={mode + state.modes[mode].status}
            run={run}
            mode={mode}
            state={state}
            canSpend={canSpend}
          />
        ))}
      </div>
      {!hideMetrics && (chat.metrics || agent.metrics) && (
        <section className="lab-card lab-stack">
          <h2>Предварительные автоматические метрики</h2>
          <small>Без экспертной проверки. Прочерк означает отсутствие данных.</small>
          <Comparison
            data={{ chat: chat.metrics ?? undefined, agent: agent.metrics ?? undefined }}
          />
          <a className="row" download href={prefix + runPath(run) + '/auto.csv'}>
            <Download />
            Таблица CSV
          </a>
        </section>
      )}
    </>
  )
}

type Results = {
  metrics: Partial<
    Record<Mode, { all: SetOfMetrics & { classification?: Record<string, SetOfMetrics> } }>
  >
}
export function Report({ run }: { run: Run }) {
  const ready = run.ready.includes('report')
  const url = runPath(run) + '/export/report.'
  const query = useQuery({
    queryKey: ['report', run.name],
    queryFn: ({ signal }) => read<Results>(url + 'json', signal),
    enabled: ready,
  })
  const data = query.data?.metrics
  if (!ready)
    return (
      <section className="lab-card lab-stack">
        <h2>Итоговый отчёт</h2>
        <p>
          Завершите слепую проверку и сформируйте отчёт в разделе «Участники».
          {run.split === 'dev' && ' Предварительные метрики доступны в разделе «Автоматизация».'}
        </p>
      </section>
    )
  if (!data)
    return query.error ? (
      <ErrorNote error={query.error} retry={() => query.refetch()} />
    ) : (
      <Loading />
    )
  const rows = Object.entries(data).map(([m, result]) => [m, result.all] as const)
  const names = new Set(rows.flatMap(([, score]) => Object.keys(score.classification ?? {})))
  return (
    <section className="lab-card lab-stack">
      <h2>
        <ChartNoAxesCombined />
        Результаты эксперимента
      </h2>
      <small>Прочерк означает отсутствие данных. Число n показывает знаменатель показателя.</small>
      <div className="lab-row">
        {['csv', 'svg', 'json'].map((type) => (
          <a key={type} className="btn small" href={prefix + url + type} download>
            <Download />
            {type === 'svg' ? 'Графики SVG' : type.toUpperCase()}
          </a>
        ))}
      </div>
      <Comparison data={Object.fromEntries(rows)} />
      {[...names].map((name) => (
        <details key={name}>
          <summary>{categories[name] ?? name}</summary>
          <Comparison
            data={Object.fromEntries(rows.map(([m, score]) => [m, score.classification?.[name]]))}
          />
        </details>
      ))}
    </section>
  )
}

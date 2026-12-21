import { useState, useRef, useEffect } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FileUp, Save, UserPlus } from 'lucide-react'
import { Button, ErrorNote, Loading } from '../../shared/ui'
import { Choice } from './common'
import { post, read, prefix } from './api'

const roles = { citizen: 'Гражданин', operator: 'Оператор' }
const devices = { desktop: 'Компьютер', mobile: 'Телефон' }
const outcomes = { success: 'Самостоятельно', assisted: 'С подсказкой', failed: 'Не выполнено' }
const tasks = {
  ask: 'Задать вопрос',
  source: 'Открыть источник',
  clarify: 'Ответить на уточнение',
  call: 'Позвать оператора',
  locate: 'Найти обращение',
  verify: 'Проверить основания ответа',
  reply: 'Отправить ответ',
  keyboard: 'Управлять с клавиатуры',
  history: 'Просмотреть историю из 1 000 сообщений',
}
const byRole = {
  citizen: ['ask', 'source', 'clarify', 'call', 'keyboard', 'history'],
  operator: ['locate', 'verify', 'reply', 'keyboard', 'history'],
}
const groups: Record<string, string> = { ...roles, ...devices, ...tasks }
type Observation = {
  session: string
  role: keyof typeof roles
  device: keyof typeof devices
  task: keyof typeof tasks
  outcome: keyof typeof outcomes
  seconds: number
  ease: number | null
}
type Stats = {
  n: number
  sessions: number
  successes: number
  success_rate: number | null
  mean_seconds: number | null
  mean_ease: number | null
  rated: number
}
type UsabilityData = { observations: Observation[]; all: Stats; groups: Record<string, Stats> }
const key = ['usability']
const newSession = () => 'S-' + crypto.randomUUID().slice(0, 8).toUpperCase()
const number = (n: number | null, percent = false) =>
  n == null
    ? '—'
    : n.toLocaleString('ru-RU', {
        style: percent ? 'percent' : 'decimal',
        maximumFractionDigits: 2,
      })

function options(choices: Record<string, string>) {
  return (
    <>
      <option value="" disabled>
        Выберите
      </option>
      {Object.entries(choices).map(([k, name]) => (
        <option key={k} value={k}>
          {name}
        </option>
      ))}
    </>
  )
}
function Consent() {
  return (
    <label className="lab-check">
      <input required type="checkbox" />
      Участники согласились на проверку. Вношу только реальные наблюдения.
    </label>
  )
}

function ObservationForm({ rows }: { rows: Observation[] }) {
  const client = useQueryClient()
  const [session, chooseSession] = useState(newSession)
  const [role, setRole] = useState('')
  const [device, setDevice] = useState('')
  const [task, setTask] = useState('')
  const [outcome, setOutcome] = useState('')
  const [ease, setEase] = useState('none')
  const [seconds, setSeconds] = useState('')
  const [started, start] = useState<number>()
  const fields = useRef<HTMLFieldSetElement>(null)
  const sessions = new Set(rows.map((r) => r.session))
  const current = rows.filter((r) => r.session === session)
  const existing = current[0]
  const activeRole = existing?.role ?? role
  const activeDevice = existing?.device ?? device
  const available = Object.fromEntries(
    Object.entries(tasks).filter(
      ([id]) =>
        byRole[activeRole as Observation['role']]?.includes(id) &&
        !current.some((r) => r.task === id),
    ),
  )
  function resetStep() {
    setTask('')
    setOutcome('')
    setSeconds('')
    start(undefined)
    setEase('none')
  }
  function switchSession(id: string) {
    chooseSession(id)
    setRole('')
    setDevice('')
    resetStep()
    save.reset()
  }
  const save = useMutation({
    mutationFn: () =>
      post<UsabilityData>('/usability', {
        session,
        role: activeRole,
        device: activeDevice,
        task,
        outcome,
        seconds: Number(seconds),
        ease: ease === 'none' ? null : Number(ease),
      }),
    onSuccess: (data) => {
      client.setQueryData(key, data)
      resetStep()
    },
  })
  useEffect(() => {
    if (save.isSuccess) fields.current?.querySelector('select')?.focus()
  }, [save.isSuccess])
  const completed = Boolean(existing) && Object.keys(available).length === 0
  return (
    <form
      className="lab-card lab-stack"
      onSubmit={(e) => {
        e.preventDefault()
        if (!completed && !save.isPending && started === undefined) save.mutate()
      }}
    >
      <div className="lab-row">
        <h2 className="grow">Наблюдение</h2>
        <Button type="button" disabled={save.isPending} onClick={() => switchSession(newSession())}>
          <UserPlus />
          Новый участник
        </Button>
      </div>
      <p>
        Проводите проверку с согласия участника. Для каждого человека, устройства и роли используйте
        отдельную сессию. Код формируется случайно.
      </p>
      <div className="lab-row">
        <Choice label="Сессия" disabled={save.isPending} value={session} onChange={switchSession}>
          {[...new Set([session, ...sessions])].map((id) => (
            <option key={id}>{id}</option>
          ))}
        </Choice>
        <Choice
          label="Роль участника"
          disabled={!!existing || save.isPending}
          value={activeRole}
          onChange={(v) => {
            setRole(v)
            setTask('')
          }}
        >
          {options(roles)}
        </Choice>
        <Choice
          label="Устройство"
          disabled={!!existing || save.isPending}
          value={activeDevice}
          onChange={setDevice}
        >
          {options(devices)}
        </Choice>
        <small>Записей в сессии — {current.length}</small>
      </div>
      {completed ? (
        <p>Для этой сессии все сценарии записаны.</p>
      ) : (
        <fieldset ref={fields} key={session} disabled={save.isPending} className="lab-stack">
          <div className="lab-grid">
            <Choice label="Сценарий" disabled={!activeRole} value={task} onChange={setTask}>
              {options(available)}
            </Choice>
            <Choice label="Результат" value={outcome} onChange={setOutcome}>
              {options(outcomes)}
            </Choice>
            <div className="lab-row">
              <label className="grow">
                Время, с
                <input
                  type="number"
                  step="any"
                  min="0.001"
                  max="86400"
                  required
                  disabled={started !== undefined}
                  value={seconds}
                  onChange={(e) => setSeconds(e.target.value)}
                />
              </label>
              <Button
                type="button"
                onClick={() => {
                  if (started === undefined) {
                    setSeconds('')
                    start(performance.now())
                  } else {
                    setSeconds(((performance.now() - started) / 1000).toFixed(3))
                    start(undefined)
                  }
                }}
              >
                {started === undefined ? 'Начать отсчёт' : 'Остановить'}
              </Button>
            </div>
            <Choice label="Оценка удобства" value={ease} onChange={setEase}>
              <option value="none">Не предоставлена</option>
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </Choice>
          </div>
          <small>
            Время можно ввести вручную или измерить таймером. Оценку даёт участник от 1 (очень
            сложно) до 5 (очень легко). Сохранённые записи изменить нельзя.
          </small>
          <Consent />
          <Button
            type="submit"
            variant="primary"
            disabled={!task || started !== undefined || save.isPending}
          >
            <Save />
            Сохранить наблюдение
          </Button>
        </fieldset>
      )}
      {save.error && <ErrorNote error={save.error} />}
      {save.isSuccess && <span role="status">Наблюдение сохранено</span>}
    </form>
  )
}

function Summary({ data }: { data: UsabilityData }) {
  const rows: [string, Stats][] = [
    ['Итого', data.all],
    ...Object.entries(data.groups).map(([k, v]) => [groups[k] ?? k, v] as [string, Stats]),
  ]
  return (
    <section className="lab-card lab-stack">
      <h2>Итоги наблюдений</h2>
      {!data.all.n ? (
        <p>Пока нет записей.</p>
      ) : (
        <>
          <small>
            Успех означает выполнение без подсказки. Одна сессия может включать несколько сценариев.
            Прочерк означает отсутствие данных.
          </small>
          <div className="lab-table" tabIndex={0} role="region" aria-label="Сводная таблица">
            <table>
              <thead>
                <tr>
                  <th>Группа</th>
                  <th>Сессии</th>
                  <th>Попытки</th>
                  <th>Успехи</th>
                  <th>Доля успеха</th>
                  <th>Среднее время, с</th>
                  <th>Удобство, из 5</th>
                </tr>
              </thead>
              <tbody>
                {rows
                  .filter(([, v]) => v.n > 0)
                  .map(([label, v]) => (
                    <tr key={label}>
                      <th scope="row">{label}</th>
                      <td>{v.sessions}</td>
                      <td>{v.n}</td>
                      <td>{v.successes}</td>
                      <td>{number(v.success_rate, true)}</td>
                      <td>{number(v.mean_seconds)}</td>
                      <td>
                        {number(v.mean_ease)}
                        <small>n = {v.rated}</small>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          <details>
            <summary>Все наблюдения · {data.observations.length}</summary>
            <div className="lab-table" tabIndex={0} role="region" aria-label="Записи по сессиям">
              <table>
                <thead>
                  <tr>
                    <th>Сессия</th>
                    <th>Роль</th>
                    <th>Устройство</th>
                    <th>Сценарий</th>
                    <th>Результат</th>
                    <th>Время, с</th>
                    <th>Удобство</th>
                  </tr>
                </thead>
                <tbody>
                  {data.observations.map((row) => (
                    <tr key={row.session + row.task}>
                      <th scope="row">{row.session}</th>
                      <td>{roles[row.role]}</td>
                      <td>{devices[row.device]}</td>
                      <td>{tasks[row.task]}</td>
                      <td>{outcomes[row.outcome]}</td>
                      <td>{number(row.seconds)}</td>
                      <td>{number(row.ease)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
    </section>
  )
}

function Exchange() {
  const client = useQueryClient()
  const [file, select] = useState<File>()
  const upload = useMutation({
    mutationFn: async (file: File) =>
      post<UsabilityData>('/usability/import', { content: await file.text() }),
    onSuccess: (data) => client.setQueryData(key, data),
  })
  return (
    <section className="lab-card lab-stack">
      <div className="lab-row">
        <h2 className="grow">Обмен данными</h2>
        <a download className="btn small" href={prefix + '/usability.csv'}>
          <Download />
          Экспорт CSV
        </a>
      </div>
      <details>
        <summary>Импорт наблюдений</summary>
        <form
          className="lab-stack"
          onSubmit={(e) => {
            e.preventDefault()
            if (file) upload.mutate(file)
          }}
        >
          <p>
            Используйте формат выгрузки CSV с запятыми. Дробные числа пишите через точку. Если
            оценки нет, оставьте её пустой. Не добавляйте имена, контакты или комментарии. Повтор
            сценария в одной сессии блокирует весь импорт.
          </p>
          <label>
            Файл CSV
            <input
              type="file"
              accept=".csv"
              required
              onChange={(e) => {
                select(e.target.files?.[0])
                upload.reset()
              }}
            />
          </label>
          <Consent />
          <Button disabled={!file || upload.isPending}>
            <FileUp />
            Загрузить наблюдения
          </Button>
          {upload.error && <ErrorNote error={upload.error} />}
          {upload.isSuccess && <span role="status">Записи импортированы</span>}
        </form>
      </details>
    </section>
  )
}

export function Usability() {
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => read<UsabilityData>('/usability', signal),
  })
  if (!query.data)
    return query.error ? (
      <ErrorNote error={query.error} retry={() => query.refetch()} />
    ) : (
      <Loading />
    )
  return (
    <>
      <h1>Пользовательские испытания</h1>
      <ObservationForm rows={query.data.observations} />
      <Summary data={query.data} />
      <Exchange />
    </>
  )
}

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Archive,
  CheckCircle2,
  ClipboardList,
  FileChartColumn,
  FileLock2,
  Plus,
  RefreshCw,
  ShieldCheck,
  Users,
  Zap,
} from 'lucide-react'
import { Button, Confirm, ErrorNote, Loading } from '../../shared/ui'
import { type Run, type Role, type Mode, runPath, roles, modes, read, post, prefix } from './api'
import { Choice, Completion } from './common'
import { Automatic, Report } from './Results'
import { Usability } from './Usability'

const versions: Record<string, string> = {
  created: 'Создан',
  git: 'Коммит Git',
  source: 'Код · SHA-256',
  knowledge: 'Версия базы знаний',
  corpus: 'Материалы · SHA-256',
  dataset: 'Выборка · SHA-256',
  llm: 'Языковая модель',
  embedding: 'Эмбеддинги',
  step_limit: 'Лимит шага, с',
  cloud_timeout: 'Тайм-аут API, с',
  max_attempts: 'Попыток',
  prices: 'Тарифы, ₽ / млн токенов',
}
const tabs = [
  ['Участники', Users],
  ['Автоматизация', Zap],
  ['Обезличивание', ShieldCheck],
  ['Результаты', FileChartColumn],
  ['Файлы', Archive],
] as const
const splits = { dev: 'Разработка', control: 'Контроль' }
const downloads: Record<string, string> = {
  'run.json': 'Протокол',
  'unresolved.jsonl': 'Замечания к эталонам',
  'submissions.jsonl': 'Записи ручной работы',
  'manual.jsonl': 'Ручная обработка',
  'chat.jsonl': 'Обычный чат',
  'agent.jsonl': 'Агент',
  'audit.jsonl': 'Аудит разметки',
  'ratings.jsonl': 'Слепая проверка',
  'timing.jsonl': 'Время работы',
  'checks.jsonl': 'Подробные оценки',
  'report.json': 'Итоговые метрики',
  'report.csv': 'Таблица метрик',
  'report.svg': 'Графики',
}
const imports = ['submissions.jsonl', 'audit.jsonl', 'ratings.jsonl']
const roleList = Object.keys(roles) as Role[]
const modeList = Object.keys(modes) as Mode[]

function Create({ cancel, open }: { cancel?: () => void; open: (name: string) => void }) {
  const [split, setSplit] = useState('dev')
  const create = useMutation({
    mutationFn: (name: string) => post<Run>('/runs', { name, split }),
    onSuccess: (run) => open(run.name),
  })
  return (
    <form
      className="lab-card lab-stack"
      onSubmit={(e) => {
        e.preventDefault()
        create.mutate(String(new FormData(e.currentTarget).get('name')))
      }}
    >
      <h2>Новый эксперимент</h2>
      <div className="lab-grid">
        <label>
          Название
          <input
            name="name"
            required
            maxLength={81}
            pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]*"
            placeholder="Например, pilot-01"
            autoComplete="off"
          />
          <small>Латинские буквы и цифры, разделители — дефис или подчёркивание</small>
        </label>
        <Choice label="Выборка" value={split} onChange={setSplit}>
          <option value="dev">Разработка · 36 обращений</option>
          <option value="control">Контроль · 300 обращений</option>
        </Choice>
      </div>
      <p>
        {split === 'control' && 'До подтверждения разметки доступны только задания аудиторам. '}
        Версии кода, моделей, выборки и материалов ФНС сохранятся в протоколе. Платные запросы не
        запускаются.
      </p>
      {create.error && <ErrorNote error={create.error} />}
      <div className="lab-row">
        <Button variant="primary" disabled={create.isPending}>
          {create.isPending ? 'Подготовка…' : 'Создать эксперимент'}
        </Button>
        {cancel && (
          <Button type="button" onClick={cancel} disabled={create.isPending}>
            Отмена
          </Button>
        )}
      </div>
    </form>
  )
}

function ParticipantList({ run }: { run: Run }) {
  const client = useQueryClient()
  const [role, setRole] = useState<Role>('manual')
  const [name, setName] = useState('')
  const add = useMutation({
    mutationFn: () =>
      post<{ password: string }>(runPath(run) + '/participants', { role, name: name.trim() }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['runs'] }),
  })
  return (
    <section className="lab-card lab-stack">
      <h2>
        <Users /> Добавить участника
      </h2>
      {add.data ? (
        <div className="lab-callout lab-stack">
          <strong>
            Код для {name} · {roles[role]}
          </strong>
          <input
            aria-label="Код участника"
            readOnly
            value={add.data.password}
            onFocus={(e) => e.target.select()}
          />
          <p>
            Передайте код лично. Он показывается один раз. Участник вводит его на странице
            /research.
          </p>
          <Button
            onClick={() => {
              add.reset()
              setName('')
            }}
          >
            Скрыть код
          </Button>
        </div>
      ) : (
        <form
          className="lab-row"
          onSubmit={(e) => {
            e.preventDefault()
            add.mutate()
          }}
        >
          <label className="grow">
            Псевдоним
            <input
              required
              autoComplete="off"
              maxLength={40}
              placeholder="Без персональных данных"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <Choice label="Роль" value={role} onChange={(s) => setRole(s as Role)}>
            {roleList.map((r) => (
              <option key={r} value={r}>
                {roles[r]}
              </option>
            ))}
          </Choice>
          <Button variant="primary" disabled={add.isPending || !name.trim()}>
            <Plus />
            Создать код
          </Button>
        </form>
      )}
      {add.error && <ErrorNote error={add.error} />}
      <small>
        Выдайте каждому человеку отдельный псевдоним и одну роль. Для спорных оценок потребуется
        второй независимый проверяющий.
      </small>
    </section>
  )
}

function useRunAction(run: Run) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async ({ path, body }: { path: string; body: object }) => {
      const data =
        'content' in body && body.content instanceof File
          ? { ...body, content: await body.content.text() }
          : body
      return post<Run>(runPath(run) + '/' + path, data)
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ['runs'] }),
  })
}

function Stage({ role, run }: { role: Role; run: Run }) {
  const action = useRunAction(run)
  const people = run.participants.filter((p) => p.role === role)
  const sealed = run.ready.includes(role === 'review' ? 'report' : role)
  const blocked =
    role === 'review' && !run.ready.includes('blind')
      ? 'Сначала подготовьте обезличенные задания.'
      : role === 'manual' && run.split === 'control' && !run.ready.includes('audit')
        ? 'Сначала подтвердите контрольную разметку.'
        : ''
  const bad = role === 'audit' && run.invalid_audits > 0
  const canSeal =
    people.some((p) => p.done > 0) &&
    people.every((p) => p.total === p.done) &&
    !(role === 'review' && run.disputed)
  return (
    <section className="lab-card lab-stack">
      <div className="lab-row">
        <h2 className="grow">
          <ClipboardList />
          {roles[role]}
        </h2>
        {sealed && (
          <span className="tag">
            <CheckCircle2 />
            Этап завершён
          </span>
        )}
      </div>
      {people.map((person) => (
        <div key={person.name} className="lab-row lab-person">
          <b className="grow">{person.name}</b>
          <Completion {...person} />
          {person.revoked ? (
            <small>Доступ закрыт</small>
          ) : (
            <Confirm
              title="Закрыть доступ?"
              description={'Код и сессия участника ' + person.name + ' перестанут действовать.'}
              confirm="Закрыть доступ"
              onConfirm={() => action.mutate({ path: 'revoke', body: { name: person.name } })}
            >
              <Button size="sm" variant="link" disabled={action.isPending}>
                Отозвать код
              </Button>
            </Confirm>
          )}
        </div>
      ))}
      {!people.length && <p>Пока нет участников с этой ролью.</p>}
      {bad && (
        <div className="lab-warning">
          Замечаний к разметке — {run.invalid_audits}. Выгрузите замечания в разделе «Файлы». После
          исправления данных начните новый эксперимент.
        </div>
      )}
      {role === 'review' && run.disputed > 0 && (
        <div className="lab-warning">
          Спорных оценок — {run.disputed}. Назначьте независимую проверку.
        </div>
      )}
      {blocked ? (
        <small>{blocked}</small>
      ) : (
        !sealed && (
          <div className="lab-row">
            <Button
              disabled={action.isPending || !people.some((p) => !p.revoked)}
              onClick={() => action.mutate({ path: 'assign', body: { role } })}
            >
              Распределить задания
            </Button>
            <Confirm
              title={'Завершить этап «' + roles[role] + '»?'}
              description="Результаты будут зафиксированы. После этого изменить их нельзя."
              confirm="Подтвердить"
              onConfirm={() => action.mutate({ path: 'seal', body: { role } })}
            >
              <Button disabled={action.isPending || bad || !canSeal}>
                {role === 'review' ? 'Сформировать отчёт' : 'Завершить этап'}
              </Button>
            </Confirm>
            {action.isSuccess && action.variables.path === 'assign' && (
              <small role="status">Задания распределены</small>
            )}
          </div>
        )
      )}
      {action.error && <ErrorNote error={action.error} />}
    </section>
  )
}

function Blind({ run }: { run: Run }) {
  const action = useRunAction(run)
  const [selected, select] = useState(modeList)
  const ready = selected.filter((m) => run.ready.includes(m))
  const locked = run.ready.includes('blind')
  return (
    <section className="lab-card lab-stack">
      <h2>Задания для слепой проверки</h2>
      {locked ? (
        <p>Задания подготовлены. Распределите их между проверяющими в разделе «Участники».</p>
      ) : (
        <>
          <p>
            В пакет войдут исходные обращения, уточнения и обезличенные ответы. Режимы обработки и
            время работы останутся скрытыми.
          </p>
          {modeList.map((mode) => (
            <label className="lab-check" key={mode}>
              <input
                type="checkbox"
                checked={ready.includes(mode)}
                disabled={!run.ready.includes(mode) || run.split === 'control'}
                onChange={(e) =>
                  select(
                    e.target.checked ? [...selected, mode] : selected.filter((s) => s !== mode),
                  )
                }
              />
              {modes[mode]} <small>{run.ready.includes(mode) ? 'Готово' : 'Нет результатов'}</small>
            </label>
          ))}
          <small>
            Для контрольной выборки требуются все три режима. После формирования пакета добавить
            режимы нельзя.
          </small>
          <Confirm
            title="Сформировать пакет?"
            description={
              'Режимы обработки — ' +
              ready.map((m) => modes[m]).join(', ') +
              '. Выбор будет зафиксирован.'
            }
            confirm="Сформировать"
            onConfirm={() => action.mutate({ path: 'blind', body: { modes: ready } })}
          >
            <Button
              variant="primary"
              disabled={
                action.isPending || !ready.length || (run.split === 'control' && ready.length !== 3)
              }
            >
              Обезличить ответы
            </Button>
          </Confirm>
        </>
      )}
      {action.error && <ErrorNote error={action.error} />}
    </section>
  )
}

function Files({ run }: { run: Run }) {
  const [file, setFile] = useState(imports[0]!)
  const [input, choose] = useState<File>()
  const action = useRunAction(run)
  return (
    <>
      <section className="lab-card lab-stack">
        <h2>Обмен результатами</h2>
        <p>
          Импортируйте записи в формате JSONL из того же эксперимента. Готовые результаты защищены
          от перезаписи.
        </p>
        <div className="lab-row">
          <Choice label="Тип данных" value={file} onChange={setFile}>
            {imports.map((f) => (
              <option value={f} key={f}>
                {downloads[f]}
              </option>
            ))}
          </Choice>
          <label className="grow">
            Файл
            <input type="file" accept=".jsonl" onChange={(e) => choose(e.target.files?.[0])} />
          </label>
          <Button
            disabled={!input || action.isPending}
            onClick={() => {
              if (input) action.mutate({ path: 'import', body: { file, content: input } })
            }}
          >
            Импортировать
          </Button>
        </div>
        {action.error && <ErrorNote error={action.error} />}
        {action.isSuccess && <span role="status">Данные загружены</span>}
      </section>
      <section className="lab-card lab-stack">
        <h2>Экспорт</h2>
        <div className="lab-grid">
          {Object.entries(downloads)
            .filter(([f]) => run.files?.includes(f))
            .map(([f, label]) => (
              <a download={f} key={f} href={prefix + runPath(run) + '/export/' + f}>
                {label} · {f}
              </a>
            ))}
        </div>
      </section>
    </>
  )
}

function Experiment({ run }: { run: Run }) {
  const [tab, setTab] = useState(0)
  return (
    <>
      <section className="lab-card lab-stack">
        <div className="lab-row">
          <h2 className="grow">{run.name}</h2>
          <span className="tag">
            {splits[run.split]} · {run.total} обращений
          </span>
          {Boolean(run.spec.demo) && <span className="tag urgent">Демо</span>}
        </div>
        <details>
          <summary>
            <FileLock2 />
            Версии и настройки
          </summary>
          <dl>
            {Object.entries(versions).map(([field, label]) => {
              const value = run.spec[field]
              return (
                <div key={field}>
                  <dt>{label}</dt>
                  <dd>
                    {value == null || value === ''
                      ? 'Нет данных'
                      : field === 'created'
                        ? new Date(String(value)).toLocaleString('ru-RU')
                        : String(value)}
                  </dd>
                </div>
              )
            })}
          </dl>
        </details>
        <nav className="lab-tabs" aria-label="Разделы эксперимента">
          {tabs.map(([name, Icon], i) => (
            <button key={name} aria-pressed={tab === i} onClick={() => setTab(i)}>
              <Icon />
              {name}
            </button>
          ))}
        </nav>
      </section>
      {tab === 0 && (
        <>
          <ParticipantList run={run} />
          {(['audit', 'manual', 'review'] as const).map((role) => (
            <Stage key={role} role={role} run={run} />
          ))}
        </>
      )}
      {tab === 1 && <Automatic run={run} />}
      {tab === 2 && <Blind run={run} />}
      {tab === 3 && <Report run={run} />}
      {tab === 4 && <Files run={run} />}
    </>
  )
}

export function Coordinator() {
  const [usability, setUsability] = useState(false)
  return (
    <div className="lab-wrap lab-stack">
      <nav className="lab-tabs lab-navigation" aria-label="Разделы координатора">
        <button aria-pressed={!usability} onClick={() => setUsability(false)}>
          Эксперименты
        </button>
        <button aria-pressed={usability} onClick={() => setUsability(true)}>
          Пользовательские испытания
        </button>
      </nav>
      {usability ? <Usability /> : <Experiments />}
    </div>
  )
}

function Experiments() {
  const [selection, select] = useState('')
  const [creating, create] = useState(false)
  const runs = useQuery({
    queryKey: ['runs'],
    queryFn: ({ signal }) => read<Run[]>('/runs', signal),
    refetchInterval: 15000,
  })
  const current = runs.data?.find((r) => r.name === selection) ?? runs.data?.[0]
  if (!runs.data)
    return runs.error ? <ErrorNote error={runs.error} retry={() => runs.refetch()} /> : <Loading />
  return (
    <>
      <div className="lab-row">
        <h1 className="grow">Эксперименты</h1>
        {current && !creating && (
          <>
            <select
              aria-label="Эксперимент"
              value={current.name}
              onChange={(e) => select(e.target.value)}
            >
              {runs.data.map((r) => (
                <option key={r.name}>{r.name}</option>
              ))}
            </select>
            <Button
              variant="icon"
              aria-label="Обновить список"
              disabled={runs.isFetching}
              onClick={() => runs.refetch()}
            >
              <RefreshCw />
            </Button>
            <Button variant="primary" onClick={() => create(true)}>
              <Plus />
              Новый эксперимент
            </Button>
          </>
        )}
      </div>
      {runs.error && <ErrorNote error={runs.error} retry={() => runs.refetch()} />}
      {creating || !current ? (
        <Create
          cancel={current ? () => create(false) : undefined}
          open={async (name) => {
            await runs.refetch()
            select(name)
            create(false)
          }}
        />
      ) : (
        <Experiment key={current.name} run={current} />
      )}
    </>
  )
}

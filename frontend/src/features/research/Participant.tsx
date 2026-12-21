import { useState, useRef, useEffect, useEffectEvent, type RefObject } from 'react'
import { useMutation, useQueryClient, useQuery } from '@tanstack/react-query'
import { ArrowRight, Check, CirclePause, Clock, Save } from 'lucide-react'
import { Button, Loading, ErrorNote } from '../../shared/ui'
import { type Role, roles, post, read } from './api'
import { Completion } from './common'
import { type Draft, type Work, type Item, type Materials, initialDraft, submission } from './work'
import { Library, Manual } from './Manual'
import { Audit, Review } from './Assessment'

type Props = { role: Role; beforeExit: RefObject<(() => Promise<void>) | null> }
type EditProps = Props & { item: Item; materials: Materials }
type Action = { type: 'save' | 'pause' | 'submit'; draft: Draft }
const key = ['work']

function useStep({ role, item, beforeExit }: EditProps) {
  const [draft, setDraft] = useState(() => initialDraft(item, role))
  const [seconds, setSeconds] = useState(item.active)
  const [saved, setSaved] = useState(item.draft)
  const client = useQueryClient()
  // Serialize heartbeats, pauses and final submission for this step.
  const mutation = useMutation({
    scope: { id: 'assignment' },
    mutationFn: async ({ type, draft }: Action) => {
      if (type === 'submit') {
        const result = await post<Work>('/submit', { id: item.id, ...submission(role, draft) })
        client.setQueryData(key, result)
        return
      }
      const paused = type === 'pause'
      const result = await post<{ active: number }>('/save', { id: item.id, draft, paused }, paused)
      setSaved(draft)
      setSeconds(result.active)
      if (paused)
        client.setQueryData<Work>(
          key,
          (work) =>
            work && { ...work, current: { ...item, draft, paused: true, active: result.active } },
        )
    },
  })
  const pending = mutation.isPending && mutation.variables.type !== 'save'
  const changed = useRef(false)
  const save = useEffectEvent((pause: boolean) => {
    if (pending || (!pause && (!changed.current || mutation.isPending))) return
    changed.current = false
    mutation.mutate({ type: pause ? 'pause' : 'save', draft })
  })
  useEffect(() => {
    const touch = () => {
      changed.current = true
    }
    const hide = () => {
      if (document.hidden) save(true)
    }
    const events = ['pointerdown', 'keydown', 'input', 'wheel', 'touchmove']
    events.forEach((event) => window.addEventListener(event, touch, { passive: true }))
    document.addEventListener('visibilitychange', hide)
    const timer = window.setInterval(() => save(false), 10000)
    return () => {
      events.forEach((event) => window.removeEventListener(event, touch))
      document.removeEventListener('visibilitychange', hide)
      window.clearInterval(timer)
    }
  }, [])
  const { mutateAsync } = mutation
  useEffect(() => {
    beforeExit.current = async () => {
      if (!pending) await mutateAsync({ type: 'pause', draft })
    }
    return () => {
      beforeExit.current = null
    }
  }, [beforeExit, draft, mutateAsync, pending])

  return {
    draft,
    seconds,
    update: (patch: Draft) => setDraft({ ...draft, ...patch }),
    pending,
    busy: mutation.isPending,
    act: (type: Action['type']) => mutation.mutate({ type, draft }),
    saved: saved === draft,
    error: mutation.error,
  }
}

function Step(props: EditProps) {
  const { role, item, materials } = props
  const { draft, seconds, act, pending, update, error, saved, busy } = useStep(props)
  const clarify = draft.tasks?.some((t) => t.decision === 'CLARIFY')
  return (
    <>
      <div className="lab-card lab-row lab-tools">
        <small className="row grow">
          <Clock />
          Активность на шаге · {Math.floor(seconds)} с
        </small>
        <small role="status">
          {busy ? 'Сохранение…' : saved ? 'Черновик сохранён' : 'Автосохранение включено'}
        </small>
        <Button size="sm" disabled={busy} onClick={() => act('save')}>
          <Save />
          Сохранить черновик
        </Button>
        <Button size="sm" disabled={pending} onClick={() => act('pause')}>
          <CirclePause />
          Перерыв
        </Button>
      </div>
      {error && <ErrorNote error={error} />}
      <div className="lab-work">
        <form
          className="lab-stack"
          onSubmit={(e) => {
            e.preventDefault()
            if (!pending) act('submit')
          }}
        >
          <fieldset disabled={pending} className="lab-stack">
            {role === 'manual' ? (
              <Manual
                item={item}
                tasks={draft.tasks!}
                onChange={(tasks) => update({ tasks })}
                materials={materials}
              />
            ) : role === 'audit' ? (
              <Audit item={item} draft={draft} update={update} />
            ) : (
              <Review item={item} draft={draft} update={update} />
            )}
            <div className="lab-card lab-stack">
              <small>
                {clarify
                  ? 'После отправки вы получите следующую реплику гражданина.'
                  : 'После отправки результат нельзя изменить.'}
              </small>
              <Button type="submit" variant="primary" disabled={pending}>
                <Check />
                {clarify ? 'Отправить уточнение' : 'Сохранить результат'}
              </Button>
              {error && <ErrorNote error={error} />}
            </div>
          </fieldset>
        </form>
        <Library materials={materials} />
      </div>
    </>
  )
}

export function Participant(props: Props) {
  const client = useQueryClient()
  const work = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => read<Work>('/work', signal),
    staleTime: Infinity,
  })
  const materials = useQuery({
    queryKey: ['materials'],
    queryFn: ({ signal }) => read<Materials>('/materials', signal),
    staleTime: Infinity,
  })
  const next = useMutation({
    mutationFn: () => post<Work>('/next'),
    onSuccess: (data) => client.setQueryData(key, data),
  })
  const status = work.data
  const item = status?.current
  const docs = materials.data
  const title = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    if (item && !item.paused) {
      title.current?.focus({ preventScroll: true })
      title.current?.closest('main')?.scrollTo?.(0, 0)
    }
  }, [item])
  return (
    <div className="lab-wrap lab-stack">
      <div className="lab-row">
        <h1 ref={title} tabIndex={-1} className="grow">
          {roles[props.role]}
        </h1>
        {status && <Completion {...status} />}
      </div>
      {work.error && <ErrorNote error={work.error} retry={() => work.refetch()} />}
      {materials.error && <ErrorNote error={materials.error} retry={() => materials.refetch()} />}
      {(work.isPending || materials.isPending) && <Loading />}
      {status &&
        docs &&
        (item && !item.paused ? (
          <Step key={item.id} {...props} item={item} materials={docs} />
        ) : (
          <section className="lab-card lab-stack">
            <h2>
              {item?.paused
                ? 'Перерыв'
                : status.total === 0
                  ? 'Заданий пока нет'
                  : status.done === status.total
                    ? 'Все задания выполнены'
                    : status.done
                      ? 'Результат сохранён'
                      : 'Можно начинать'}
            </h2>
            {status.done < status.total ? (
              <>
                <p>
                  Работайте самостоятельно, используя только материалы эксперимента. Не вводите
                  персональные данные.
                </p>
                <small>
                  Автосохранение срабатывает каждые 10 секунд при действиях в окне. При скрытии
                  вкладки работа приостанавливается. Долгое чтение без действий может не учитываться
                  целиком. Для выхода сохраните черновик кнопкой «Перерыв».
                </small>
                <Button variant="primary" onClick={() => next.mutate()} disabled={next.isPending}>
                  {item ? 'Продолжить' : 'Получить задание'}
                  <ArrowRight />
                </Button>
              </>
            ) : (
              <Button onClick={() => work.refetch()} disabled={work.isFetching}>
                Проверить назначения
              </Button>
            )}
            {next.error && <ErrorNote error={next.error} />}
          </section>
        ))}
    </div>
  )
}

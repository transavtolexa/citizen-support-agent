import { test, expect, type Page } from '@playwright/test'
import { item, materials, review, url } from './researchFixtures'
import type { Answer, Work } from '../src/features/research/work'

async function fits(page: Page) {
  const scroll = await page.locator('main').evaluate((el) => el.scrollWidth - el.clientWidth)
  expect(scroll).toBeLessThanOrEqual(1)
}

test('закрытый маршрут без исследовательской службы не создаёт гостевую сессию', async ({
  page,
}) => {
  const paths: string[] = []
  await page.route('**/api/**', (r) => {
    paths.push(new URL(r.request().url()).pathname)
    return r.fulfill({ status: 404 })
  })
  await page.goto('/research')
  await expect(page.getByText('Раздел исследований отключён')).toBeVisible()
  expect([...new Set(paths)]).toEqual(['/api/research/session'])
})

test('недоступная служба исследований и повторное подключение', async ({ page }) => {
  let ready = false
  await page.route('**/api/research/session', (route) =>
    route.fulfill(ready ? { json: { role: null, run: null, name: null } } : { status: 502 }),
  )
  await page.goto('/research')
  await expect(page.getByRole('heading', { name: 'Раздел исследований недоступен' })).toBeVisible()
  ready = true
  await page.getByRole('button', { name: 'Повторить подключение' }).click()
  await expect(page.getByRole('heading', { name: 'Вход в исследование' })).toBeVisible()
})

for (const width of [320, 1280, 1920]) {
  test(
    'ручной сценарий с уточнением, источником и сменой темы при ширине ' + width,
    async ({ page }, info) => {
      await page.setViewportSize({ width, height: 820 })
      let work: Work = { done: 0, total: 1, current: null }
      const calls: Answer[][] = []
      await page.route('**/api/**', (r) => {
        const req = r.request()
        const path = new URL(req.url()).pathname
        if (req.method() === 'POST') expect(req.headers()['x-research']).toBe('1')
        if (path === '/api/research/session')
          return r.fulfill({ json: { role: 'manual', name: 'Demo', run: 'sandbox' } })
        if (path === '/api/research/materials') return r.fulfill({ json: materials })
        if (path === '/api/research/next') work.current = item
        else if (path === '/api/research/save') return r.fulfill({ json: { active: 10 } })
        else if (path === '/api/research/submit') {
          const tasks = req.postDataJSON().tasks as Answer[]
          calls.push(tasks)
          work =
            tasks[0]!.decision === 'CLARIFY'
              ? {
                  ...work,
                  current: {
                    ...item,
                    id: 'second',
                    user: 'Ответ на уточнение',
                    turns: [{ user: item.user!, tasks }],
                  },
                }
              : { done: 1, total: 1, current: null }
        } else expect(path).toBe('/api/research/work')
        return r.fulfill({ json: work })
      })
      await page.goto('/research')
      await page.getByText('Получить задание').press('Enter')
      await expect(page.getByRole('heading', { name: 'Ручная обработка' })).toBeFocused()
      await page.keyboard.press('Tab')
      await expect(page.getByRole('button', { name: 'Сохранить черновик' })).toBeFocused()
      await page.keyboard.press('Tab')
      await expect(page.getByRole('button', { name: 'Перерыв' })).toBeFocused()
      await page.keyboard.press('Tab')
      await expect(page.getByLabel('Суть задачи')).toBeFocused()
      await fits(page)
      await page.getByLabel('Суть задачи').fill('Справочная информация')
      await page.getByLabel('Категория').selectOption('INN')
      await page.getByLabel('Подтема').selectOption('LOOKUP')
      await page.getByLabel('Приоритет', { exact: true }).selectOption('NORMAL')
      await page.getByLabel('Адресат').selectOption('REGISTRATION')
      await page.getByLabel('Обоснование приоритета').fill('Запрос справки')
      await page.getByLabel('Решение').selectOption('CLARIFY')
      await page.getByLabel('Уточняющий вопрос').fill('Что уточнить?')
      await page.getByText('Отправить уточнение').click()
      await expect(page.getByText('Ответ на уточнение')).toBeVisible()
      await expect(page.getByLabel('Суть задачи')).toHaveValue('Справочная информация')
      await page.getByLabel('Тёмная тема').click()
      await page.getByLabel('Поиск по материалам').fill('зафиксированного')
      await page.locator('summary').filter({ hasText: 'Пример источника' }).click()
      await expect(page.getByText(materials.documents[0]!.excerpt)).toBeVisible()
      await fits(page)
      await page.screenshot({ path: info.outputPath('manual.png'), animations: 'disabled' })
      await page.getByLabel('Решение').selectOption('ANSWER')
      await page.getByLabel('Ответ гражданину').fill('Тестовый ответ')
      await page.getByText('Сохранить результат').click()
      expect(calls).toHaveLength(1)
      await page.getByLabel('Добавить источник').selectOption(url)
      await page.getByText('Сохранить результат').click()
      await expect(page.getByText('Все задания выполнены')).toBeVisible()
      expect(calls[1]).toMatchObject([
        { decision: 'ANSWER', reply: 'Тестовый ответ', task_id: 1, sources: [url] },
      ])
    },
  )
}

test('координатор создаёт эксперимент и распределяет задания без запросов к моделям', async ({
  page,
}, info) => {
  let created = false
  const run = {
    name: 'pilot-ui',
    split: 'dev',
    spec: { demo: true, knowledge: 'x'.repeat(64) },
    total: 36,
    participants: [] as object[],
    ready: [],
    disputed: 0,
    invalid_audits: 0,
  }
  const actions: string[] = []
  await page.route('**/api/**', (r) => {
    const req = r.request()
    const path = new URL(req.url()).pathname
    if (req.method() === 'POST') actions.push(path)
    if (path === '/api/research/session')
      return r.fulfill({ json: { role: 'coordinator', name: null, run: null } })
    if (path === '/api/research/runs') {
      if (req.method() === 'GET') return r.fulfill({ json: created ? [run] : [] })
      created = true
      return r.fulfill({ json: run })
    }
    if (path.endsWith('/participants')) {
      run.participants.push({ name: 'Tester', role: 'manual', done: 0, total: 0 })
      return r.fulfill({ json: { password: 'synthetic' } })
    }
    expect(path).toBe('/api/research/runs/pilot-ui/assign')
    return r.fulfill({ json: run })
  })
  await page.goto('/research')
  await page.getByLabel(/^Название/).fill(run.name)
  await page.getByText('Создать эксперимент').click()
  await page.getByLabel('Псевдоним').fill('Tester')
  await page.getByText('Создать код').click()
  await expect(page.getByLabel('Код участника')).toHaveValue('synthetic')
  await page.getByText('Скрыть код').click()
  const stage = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Ручная обработка' }) })
  await stage.getByText('Распределить задания').click()
  await expect(stage.getByText('Задания распределены')).toBeVisible()
  await page.setViewportSize({ width: 1920, height: 1080 })
  await page.locator('main').evaluate((el) => (el.scrollTop = 0))
  await fits(page)
  await page.screenshot({ path: info.outputPath('coordinator.png'), animations: 'disabled' })
  await page.setViewportSize({ width: 320, height: 680 })
  await page.getByText('Версии и настройки').click()
  await fits(page)
  expect(actions).toEqual([
    '/api/research/runs',
    '/api/research/runs/pilot-ui/participants',
    '/api/research/runs/pilot-ui/assign',
  ])
})

for (const role of ['audit', 'review']) {
  test('независимая проверка на синтетической фикстуре · ' + role, async ({ page }, info) => {
    await page.route('**/api/**', (r) => {
      const path = new URL(r.request().url()).pathname
      if (path === '/api/research/session')
        return r.fulfill({ json: { role, name: 'Demo', run: 'sandbox' } })
      if (path === '/api/research/materials') return r.fulfill({ json: materials })
      if (path === '/api/research/submit')
        return r.fulfill({ json: { current: null, total: 1, done: 1 } })
      expect(path).toBe('/api/research/work')
      return r.fulfill({
        json: { current: role === 'review' ? review : { ...review, turns: [] }, done: 0, total: 1 },
      })
    })
    await page.goto('/research')
    await expect(page.getByText('Эталон 1 · Первая цель')).toBeVisible()
    await page.screenshot({ path: info.outputPath(role + '.png'), animations: 'disabled' })
    if (role === 'review') {
      await page.getByLabel('Соответствие для эталона 1').selectOption('4')
      await page.getByLabel('Первый полезный ответ').selectOption('1')
      await page.getByLabel('Спорная оценка', { exact: false }).check()
      await page.getByLabel('Комментарий · обязателен').fill('Пример спорного случая')
    }
    for (const radio of await page.getByLabel('Да', { exact: true }).all()) await radio.check()
    await page.getByText('Сохранить результат').click()
    await expect(page.getByText('Все задания выполнены')).toBeVisible()
  })
}

test('ввод, просмотр и импорт синтетических наблюдений на телефоне и компьютере', async ({
  page,
}, info) => {
  let state = { observations: [] as object[], all: { n: 0 }, groups: {} }
  const actions: string[] = []
  await page.route('**/api/**', (r) => {
    const req = r.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/research/session')
      return r.fulfill({ json: { role: 'coordinator', name: null, run: null } })
    if (path === '/api/research/runs') return r.fulfill({ json: [] })
    if (req.method() === 'POST') {
      actions.push(path)
      expect(req.headers()['x-research']).toBe('1')
      if (path.endsWith('/import')) {
        expect(req.postDataJSON().content).toContain('S-AD00FFFF')
      } else {
        const all = {
          n: 1,
          sessions: 1,
          successes: 1,
          success_rate: 1,
          mean_seconds: 5,
          mean_ease: null,
          rated: 0,
        }
        state = { observations: [req.postDataJSON()], all, groups: { citizen: all, ask: all } }
      }
    }
    return r.fulfill({ json: state })
  })
  await page.setViewportSize({ width: 320, height: 680 })
  await page.goto('/research')
  await page.getByRole('button', { name: 'Пользовательские испытания' }).press('Enter')
  await expect(page.getByText('Пока нет записей.')).toBeVisible()
  await fits(page)
  await page.getByLabel('Роль участника').selectOption('citizen')
  await page.getByLabel('Устройство').selectOption('mobile')
  await page.getByLabel('Сценарий').selectOption('ask')
  await page.getByLabel('Результат').selectOption('success')
  await page.getByLabel('Время, с').fill('5')
  await page.getByRole('checkbox').press('Space')
  await page.getByText('Сохранить наблюдение').press('Enter')
  await expect(page.getByLabel('Сценарий')).toBeFocused()
  await page.getByText('Все наблюдения', { exact: false }).click()
  await expect(page.getByRole('region', { name: 'Записи по сессиям' })).toBeVisible()
  await fits(page)
  await page.setViewportSize({ width: 1920, height: 1080 })
  await page.locator('main').evaluate((el) => (el.scrollTop = 0))
  await fits(page)
  await page.screenshot({ path: info.outputPath('observations.png'), animations: 'disabled' })
  await page.getByText('Импорт наблюдений').click()
  await page.getByLabel('Файл CSV').setInputFiles({
    name: 'sample.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(
      'session,role,device,task,outcome,seconds,ease\nS-AD00FFFF,citizen,mobile,ask,success,8,\n',
    ),
  })
  await page.getByRole('checkbox').last().check()
  await page.getByText('Загрузить наблюдения').click()
  await expect(page.getByText('Записи импортированы')).toBeVisible()
  expect(actions).toEqual(['/api/research/usability', '/api/research/usability/import'])
})

test('после прерывания dev продолжение требует актуального согласия', async ({ page }) => {
  const mode = {
    status: 'incomplete',
    processed: 4,
    resumable: true,
    total: 36,
    estimate_rub: 3.2,
    metrics: null,
  }
  const run = {
    name: 'resume-test',
    split: 'dev',
    spec: {},
    total: 36,
    participants: [],
    ready: [],
    disputed: 0,
    invalid_audits: 0,
  }
  const state = {
    enabled: true,
    reason: null,
    price_date: '2026',
    rates: [1, 2, 3],
    remaining_rub: 12,
    modes: { agent: mode, chat: { ...mode, resumable: false } },
  }
  const posted: unknown[] = []
  await page.route('**/api/**', (r) => {
    const req = r.request()
    const path = new URL(req.url()).pathname
    if (path === '/api/research/session')
      return r.fulfill({ json: { role: 'coordinator', run: null, name: null } })
    if (path === '/api/research/runs') return r.fulfill({ json: [run] })
    expect(path).toBe('/api/research/runs/resume-test/auto')
    if (req.method() === 'POST') {
      posted.push(req.postDataJSON())
      mode.status = 'running'
    }
    return r.fulfill({ json: state })
  })
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('/research')
  await page.getByText('Автоматизация').click()
  const resume = page.getByRole('button', { name: 'Продолжить' })
  await expect(resume).toBeDisabled()
  await page.getByLabel('Новый лимит на продолжение, ₽').fill('6')
  await resume.click()
  await expect(page.getByRole('dialog')).toContainText('Уже обработано 4 из 36')
  await page.keyboard.press('Escape')
  expect(posted).toHaveLength(0)
  await resume.press('Enter')
  const confirm = page.getByText('Подтверждаю продолжение')
  await expect(confirm).toBeInViewport()
  await confirm.click()
  await expect(page.getByText('Выполняется')).toBeVisible()
  expect(posted).toEqual([
    { mode: 'agent', resume: true, processed: 4, limit_rub: 6, confirmed: true },
  ])
})

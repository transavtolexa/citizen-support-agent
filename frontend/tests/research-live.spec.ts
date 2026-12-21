import { test, expect, type Page } from '@playwright/test'
import { roles, type Role } from '../src/features/research/api'

// Only exercise drafts in an isolated demo. Never submit outcomes to a real research service.
async function login(page: Page, password: string) {
  await page.getByLabel('Код доступа').fill(password)
  await page.getByRole('button', { name: 'Войти' }).click()
}

async function invite(page: Page, role: Role) {
  await page.getByLabel('Псевдоним').fill('qa-' + role)
  await page.getByLabel('Роль').selectOption(role)
  await page.getByRole('button', { name: 'Создать код' }).click()
  const code = await page.getByLabel('Код участника').inputValue()
  await page.getByText('Скрыть код').click()
  const stage = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: roles[role] }) })
  if (role === 'review') {
    await expect(stage.getByText('Сначала подготовьте обезличенные задания.')).toBeVisible()
  } else {
    await stage.getByRole('button', { name: 'Распределить задания' }).click()
    await expect(stage.getByText('Задания распределены')).toBeVisible()
  }
  return code
}

async function observations(page: Page) {
  const submissions: string[] = []
  await page.route('**/api/research/usability**', (route) => {
    if (route.request().method() === 'GET') return route.continue()
    submissions.push(route.request().method())
    return route.abort()
  })
  await page.getByRole('button', { name: 'Пользовательские испытания' }).click()
  await expect(page.getByRole('heading', { name: 'Итоги наблюдений' })).toBeVisible()
  await page.getByLabel('Роль участника').selectOption('operator')
  await page.getByLabel('Устройство').selectOption('desktop')
  await expect(page.getByRole('option', { name: 'Задать вопрос' })).toHaveCount(0)
  await page.getByLabel('Сценарий').selectOption('verify')
  await page.getByLabel('Результат').selectOption('assisted')
  await page.getByText('Начать отсчёт').click()
  const field = page.getByLabel('Время, с')
  await expect(field).toBeDisabled()
  await page.getByText('Остановить', { exact: true }).click()
  expect(Number(await field.inputValue())).toBeGreaterThan(0)
  await page.getByText('Сохранить наблюдение').click()
  await expect(page.getByRole('checkbox')).toBeFocused()
  await expect(page.getByRole('checkbox')).not.toBeChecked()
  await page.getByText('Новый участник').click()
  await expect(page.getByLabel('Роль участника')).toHaveValue('')
  await expect(field).toHaveValue('')
  expect(submissions).toEqual([])
}

async function checkManual(member: Page) {
  const draft = 'Проверка автосохранения без отправки'
  await member.getByRole('button', { name: 'Получить задание' }).click()
  const field = member.getByLabel('Суть задачи')
  await expect(field).toBeVisible()
  await expect(member.getByText('Обязательные сведения')).toHaveCount(0)
  await expect(member.getByRole('heading', { name: 'Проверка эталона' })).toHaveCount(0)
  const heartbeat = member.waitForResponse(
    (response) =>
      response.url().endsWith('/api/research/save') &&
      response.request().postDataJSON().paused === false,
    { timeout: 25000 },
  )
  await field.fill(draft)
  expect((await heartbeat).ok()).toBe(true)
  await expect(member.getByText('Черновик сохранён')).toBeVisible()
  const status = await member.request.get('/api/research/work')
  expect(status.ok()).toBe(true)
  const item = (await status.json()).current
  expect(Object.keys(item).sort()).toEqual([
    'active',
    'dispute',
    'draft',
    'id',
    'paused',
    'turns',
    'user',
  ])
  expect(item.turns).toHaveLength(0)
  expect(item.active).toBeGreaterThan(0)
  expect(item.paused).toBe(false)
  expect(item.draft.tasks[0].summary).toBe(draft)
  const material = await member.request.get('/api/research/materials')
  expect(Object.keys(await material.json()).sort()).toEqual(['documents', 'guide', 'routes'])
  await member.getByRole('button', { name: 'Перерыв' }).click()
  await expect(member.getByRole('button', { name: 'Продолжить' })).toBeVisible()
  await member.reload()
  await member.getByRole('button', { name: 'Продолжить' }).click()
  await expect(field).toHaveValue(draft)
}

test('исследование в Docker — роли, доступ, автосохранение и форма наблюдений', async ({
  page,
  browser,
}) => {
  const password = process.env.RESEARCH_PASSWORD
  test.skip(!password, 'Нужен RESEARCH_PASSWORD из временного демостенда')
  test.setTimeout(90000)
  const guest = await page.request.get('/api/v1/session')
  expect(guest.ok()).toBe(true)
  expect((await guest.json()).simulation_only, 'Нужен стенд без API-ключей').toBe(true)
  await page.goto('/research')
  await login(page, password!)
  await expect(page.getByRole('heading', { name: 'Эксперименты' })).toBeVisible()
  const create = page.getByRole('button', { name: 'Новый эксперимент' })
  if (await create.isVisible()) await create.click()
  const id = 'smoke-' + Date.now()
  await page.getByLabel(/^Название/).fill(id)
  await page.getByLabel('Выборка').selectOption('dev')
  await page.getByRole('button', { name: 'Создать эксперимент' }).click()
  await expect(page.getByRole('heading', { name: id })).toBeVisible({ timeout: 20000 })
  const codes = {
    manual: await invite(page, 'manual'),
    audit: await invite(page, 'audit'),
    review: await invite(page, 'review'),
  }
  await page.getByRole('button', { name: 'Автоматизация' }).click()
  await expect(page.getByRole('heading', { name: 'Бюджет Cloud.ru' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Запустить' }).first()).toBeDisabled()
  expect((await page.request.get('/api/research/work')).status()).toBe(403)
  await observations(page)
  const member = await browser.newPage()
  const submitted: string[] = []
  try {
    await member.route('**/api/research/submit', (route) => {
      submitted.push('submit')
      return route.abort()
    })
    await member.goto(page.url())
    // Use the same browser session to catch leaked audit references after a role change.
    for (const role of ['audit', 'manual', 'review'] as const) {
      await login(member, codes[role])
      await expect(member.getByRole('heading', { name: roles[role] })).toBeVisible()
      await expect(member.getByRole('button', { name: 'Пользовательские испытания' })).toHaveCount(
        0,
      )
      for (const path of ['runs', 'usability', 'runs/' + id + '/export/run.json']) {
        expect((await member.request.get('/api/research/' + path)).status()).toBe(403)
      }
      if (role === 'audit') {
        await member.getByRole('button', { name: 'Получить задание' }).click()
        await expect(member.getByRole('heading', { name: 'Проверка эталона' })).toBeVisible()
        await expect(member.getByText('Обязательные сведения').first()).toBeVisible()
        await expect(member.getByLabel('Суть задачи')).toHaveCount(0)
      } else if (role === 'manual') await checkManual(member)
      else {
        await expect(member.getByText('Заданий пока нет')).toBeVisible()
        await expect(member.getByText('Обязательные сведения')).toHaveCount(0)
        await expect(member.getByLabel('Суть задачи')).toHaveCount(0)
      }
      await member.getByLabel('Выйти').click()
      await expect(member.getByLabel('Код доступа')).toBeVisible()
      expect((await member.request.get('/api/research/work')).status()).toBe(403)
    }
    expect(submitted).toEqual([])
  } finally {
    await member.close()
  }
})

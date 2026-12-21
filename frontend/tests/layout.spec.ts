import { test, expect } from '@playwright/test'
import { appeal } from '../src/mocks/appeal'
import { session, conversation, message, source } from '../src/mocks/fixtures'

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, 'EventSource', {
      value: class {
        close() {}
      },
    })
  })
})
for (const viewport of [
  { width: 1920, height: 1080 },
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
  { width: 320, height: 640 },
]) {
  test('главный экран, меню и темы при ширине ' + viewport.width, async ({ page }, info) => {
    await page.setViewportSize(viewport)
    await page.route('**/api/v1/session', (r) => r.fulfill({ json: session }))
    await page.route('**/api/v1/conversations?*', (r) =>
      r.fulfill({ json: { total: 1, items: [conversation()] } }),
    )
    await page.goto('/')
    await expect(page.getByRole('heading', { name: /Здравствуйте/ })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Как узнать свой ИНН?' })).toHaveCSS(
      'opacity',
      '1',
    )
    expect(await page.locator('body').evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(
      viewport.width,
    )
    await expect(page.getByRole('button', { name: 'Как войти в личный кабинет?' })).toHaveCSS(
      'opacity',
      '1',
    )
    await page.screenshot({ path: info.outputPath('home.png'), animations: 'disabled' })
    await page.getByRole('button', { name: 'Другие вопросы' }).click()
    await expect(page.getByRole('button', { name: 'Где проверить свой ИНН?' })).toBeVisible()
    await page.getByRole('button', { name: 'Тёмная тема' }).click()
    await expect(page.locator('html')).toHaveClass('dark')
    await expect(page.getByRole('button', { name: 'Где проверить свой ИНН?' })).toHaveCSS(
      'opacity',
      '1',
    )
    await page.mouse.move(0, 0)
    await expect(
      page.getByRole('button', { name: 'Не пришло уведомление. Что делать?' }),
    ).toHaveCSS('opacity', '1')
    await page.screenshot({ path: info.outputPath('dark.png'), animations: 'disabled' })
    if (viewport.width < 1000) {
      await page.getByRole('button', { name: 'История диалогов' }).click()
      await expect(page.getByRole('dialog')).toBeVisible()
    }
    await page.getByRole('button', { name: 'О сервисе' }).click()
    await expect(page.getByText('Понятно')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByText('Понятно')).toHaveCount(0)
  })

  test(
    'оператор в трёх панелях или вкладках при ширине ' + viewport.width,
    async ({ page }, info) => {
      await page.setViewportSize(viewport)
      const card = appeal()
      await page.route('**/api/v1/session', (r) =>
        r.fulfill({ json: { ...session, operator: 'Анна' } }),
      )
      await page.route('**/api/v1/operator/appeals?*', (r) =>
        r.fulfill({ json: { total: 1, items: [card] } }),
      )
      await page.route('**/api/v1/operator/appeals/1?*', (r) => r.fulfill({ json: card }))
      await page.goto('/operator')
      await page.getByText(card.summary).click()
      await expect(page.getByText('Взять в работу')).toBeVisible()
      await expect(page.getByText('Как узнать ИНН', { exact: true })).toBeVisible()
      expect(await page.locator('body').evaluate((el) => el.scrollWidth)).toBeLessThanOrEqual(
        viewport.width,
      )
      await expect(page.getByText('Как узнать ИНН', { exact: true })).toBeInViewport()
      await page.screenshot({ path: info.outputPath('dialog.png'), animations: 'disabled' })
      if (viewport.width < 1000) await page.getByRole('button', { name: 'Разбор' }).click()
      await expect(page.getByText('Узнать ИНН физического лица')).toBeVisible()
      await page.screenshot({ path: info.outputPath('inspect.png') })
      await page.getByRole('button', { name: 'Меню профиля' }).click()
      await expect(page.getByText('Выйти из кабинета')).toBeVisible()
    },
  )
}

test('пустая история, управление с клавиатуры и повтор после сбоя', async ({ page }) => {
  const sample = conversation()
  const posted: string[] = []
  await page.route('**/api/v1/session', (r) => r.fulfill({ json: session }))
  await page.route('**/api/v1/conversations?*', (r) => r.fulfill({ json: { total: 0, items: [] } }))
  await page.route('**/api/v1/conversations', (r) => r.fulfill({ json: sample }))
  await page.route('**/api/v1/conversations/12/messages*', (r) => {
    const req = r.request()
    if (req.method() === 'POST') {
      posted.push(req.headers()['idempotency-key']!)
      if (posted.length === 1)
        return r.fulfill({ status: 503, json: { detail: 'Временная ошибка' } })
      return r.fulfill({ json: { ok: true } })
    }
    return r.fulfill({
      json: {
        conversation: { ...sample, stage: posted.length > 1 ? 'verifying' : null },
        items: [],
        has_more: false,
      },
    })
  })
  await page.goto('/')
  await expect(page.getByText('Здесь появятся ваши диалоги')).toBeVisible()
  const theme = page.getByRole('button', { name: 'Тёмная тема' })
  await theme.focus()
  await page.keyboard.press('Space')
  await expect(page.locator('html')).toHaveClass('dark')
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Меню профиля')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('menu')).toBeVisible()
  await page.keyboard.press('Escape')
  const field = page.getByLabel('Ваш вопрос')
  await field.fill('Первая строка')
  await field.press('Shift+Enter')
  await field.pressSequentially('Вторая строка')
  await expect(field).toHaveValue('Первая строка\nВторая строка')
  await field.press('Enter')
  await expect(page.getByRole('alert')).toContainText('Временная ошибка')
  await expect(field).toHaveValue('Первая строка\nВторая строка')
  await page.getByText('Повторить').press('Enter')
  await expect(page.getByRole('status')).toContainText('Проверяю')
  expect(posted).toEqual([posted[0], posted[0]])
})

test('длинные многострочные ответы и ссылки помещаются на узких и широких экранах', async ({
  page,
}) => {
  const card = conversation()
  const long = 'а'.repeat(2000)
  await page.route('**/api/v1/session', (r) => r.fulfill({ json: session }))
  await page.route('**/api/v1/conversations?*', (r) =>
    r.fulfill({ json: { total: 1, items: [card] } }),
  )
  await page.route('**/api/v1/conversations/12/read', (r) => r.fulfill({ json: { ok: true } }))
  await page.route('**/api/v1/conversations/12/messages*', (r) =>
    r.fulfill({
      json: {
        conversation: card,
        has_more: false,
        items: [
          message({ text: long }),
          message({
            id: 2,
            role: 'agent',
            text: 'Первая строка\n\n' + long + '\n\nВторая строка',
            sources: [{ ...source, title: long }],
          }),
        ],
      },
    }),
  )
  await page.goto('/chat/12')
  const log = page.getByRole('log')
  await expect(log.getByText('Вторая строка')).toBeVisible()
  await expect(log.getByRole('link')).toHaveAttribute('target', '_blank')
  for (const width of [320, 390, 768, 1024, 1440, 1920]) {
    await page.setViewportSize({ width, height: 800 })
    expect(await log.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1)
    expect(
      await page.locator('#scroll').evaluate((el) => el.scrollWidth - el.clientWidth),
    ).toBeLessThanOrEqual(1)
    await expect(page.getByLabel('Ваш вопрос')).toBeInViewport()
  }
})

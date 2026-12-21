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

for (const operator of [false, true]) {
  test(
    'переписка из 1 000 сообщений · ' + (operator ? 'оператор' : 'гражданин'),
    async ({ page }) => {
      test.setTimeout(60000)
      await page.setViewportSize({ width: 320, height: 680 })
      const card = appeal()
      const chat = conversation()
      const entries = Array.from({ length: 1000 }, (_, index) => {
        const id = index + 1
        const role = id % 2 ? 'citizen' : operator ? 'operator' : 'agent'
        const text = 'Сообщение № ' + id
        return message({
          id,
          role,
          text: role === 'citizen' ? text : '**' + text + '**',
          sources: id % 100 === 0 ? [source] : [],
        })
      })
      const cursors: number[] = []
      await page.route('**/api/v1/session', (r) =>
        r.fulfill({ json: { ...session, operator: operator ? 'Анна' : null } }),
      )
      await page.route(
        operator ? '**/api/v1/operator/appeals?*' : '**/api/v1/conversations?*',
        (r) => r.fulfill({ json: { total: 1, items: [operator ? card : chat] } }),
      )
      await page.route(
        operator ? '**/api/v1/operator/appeals/1?*' : '**/api/v1/conversations/12/messages*',
        (r) => {
          const query = new URL(r.request().url()).searchParams
          const before = Number(query.get('before'))
          if (before) cursors.push(before)
          const end = before ? before - 1 : entries.length
          const start = Math.max(0, end - Number(query.get('limit')))
          const batch = entries.slice(start, end)
          return r.fulfill({
            json: operator
              ? { ...card, messages: batch, has_more: start > 0 }
              : { conversation: chat, items: batch, has_more: start > 0 },
          })
        },
      )
      await page.goto(operator ? '/operator' : '/chat/12')
      const thread = page.getByRole('region', { name: 'Переписка' })
      const bubbles = thread.locator('.bubble')
      await expect(page.locator(operator ? '#opThread .bubble' : '#scroll .bubble')).toHaveCount(
        100,
      )
      if (operator) await page.getByText(card.summary).click()
      const last = thread.getByText('Сообщение № 1000', { exact: true })
      await expect(last).toBeInViewport()
      await thread.focus()
      await expect(thread).toBeFocused()
      if (operator) {
        await page.getByRole('button', { name: 'Разбор', exact: true }).click()
        await expect(page.getByRole('heading', { name: 'Разбор обращения' })).toBeVisible()
        await page.getByRole('button', { name: 'Диалог', exact: true }).click()
        await expect(last).toBeInViewport()
      }
      const more = thread.getByRole('button', { name: 'Ранние сообщения' })
      for (let count = 100; count < 1000; count += 100) {
        await thread.press('Home')
        await expect(more).toBeInViewport()
        const anchor = thread.getByText('Сообщение № ' + (1001 - count), { exact: true })
        await expect(anchor).toBeInViewport()
        await more.press('Enter')
        await expect(bubbles).toHaveCount(count + 100)
        await expect(anchor).toBeInViewport()
      }
      expect(cursors).toEqual([901, 801, 701, 601, 501, 401, 301, 201, 101])
      await expect(more).toHaveCount(0)
      await expect(thread.getByRole('link')).toHaveCount(10)
      const displayed = await bubbles.evaluateAll((nodes) =>
        nodes.map((el) => Number(el.textContent.match(/Сообщение № (\d+)/)?.[1])),
      )
      expect(displayed).toEqual(entries.map((entry) => entry.id))
      const first = thread.getByText('Сообщение № 1', { exact: true })
      for (const width of [320, 1440]) {
        await page.setViewportSize({ width, height: 800 })
        expect(await thread.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(
          1,
        )
        await thread.press('Home')
        await expect(first).toBeInViewport()
        await thread.press('End')
        await expect(last).toBeInViewport()
      }
    },
  )
}

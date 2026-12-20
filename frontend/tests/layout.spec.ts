import { test, expect } from '@playwright/test'
import { appeal } from '../src/mocks/appeal'
import { session, conversation } from '../src/mocks/fixtures'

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

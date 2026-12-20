import { test, expect } from '@playwright/test'
import { session, conversation } from '../src/mocks/fixtures'

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
  { width: 320, height: 640 },
]) {
  test('главный экран, меню и темы при ширине ' + viewport.width, async ({ page }, info) => {
    await page.setViewportSize(viewport)
    await page.addInitScript(() => {
      Object.defineProperty(window, 'EventSource', {
        value: class {
          close() {}
        },
      })
    })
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
    await page.screenshot({ path: info.outputPath('home.png') })
    await page.getByRole('button', { name: 'Другие вопросы' }).click()
    await expect(page.getByRole('button', { name: 'Где проверить свой ИНН?' })).toBeVisible()
    await page.getByRole('button', { name: 'Тёмная тема' }).click()
    await expect(page.locator('html')).toHaveClass('dark')
    await expect(page.getByRole('button', { name: 'Где проверить свой ИНН?' })).toHaveCSS(
      'opacity',
      '1',
    )
    await page.screenshot({ path: info.outputPath('dark.png') })
    if (viewport.width < 1000) {
      await page.getByRole('button', { name: 'История диалогов' }).click()
      await expect(page.getByRole('dialog')).toBeVisible()
    }
    await page.getByRole('button', { name: 'О сервисе' }).click()
    await expect(page.getByText('Понятно')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByText('Понятно')).toHaveCount(0)
  })
}

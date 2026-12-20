import { test, expect } from '@playwright/test'

// Run only against an isolated demo stack. These tests persist fictional conversations.
test.beforeEach(async ({ page }) => {
  const response = await page.request.get('/api/v1/session')
  expect(response.ok()).toBe(true)
  expect((await response.json()).simulation_only, 'Для проверки нужен стенд без ключей').toBe(true)
  await page.goto('/')
})

test('гражданин получает ответ, возвращается к нему и оценивает рекомендацию', async ({ page }) => {
  await page.getByRole('button', { name: 'Как узнать свой ИНН?' }).click()
  const source = page.getByRole('log').getByRole('link', { name: /Узнать ИНН/i })
  await expect(source).toHaveAttribute('href', 'https://service.nalog.ru/inn.do', {
    timeout: 15000,
  })
  await expect(source).toHaveAttribute('target', '_blank')
  await page.reload()
  await expect(source).toBeVisible()
  await page.getByRole('button', { name: 'Помогло', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Помогло', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await page.getByRole('button', { name: 'Завершить' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Завершить' }).click()
  await expect(page.getByLabel('Ваш вопрос')).toHaveCount(0)
})

test('кнопка вызова оператора сразу ставит вопрос в очередь без генерации', async ({ page }) => {
  const actions: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    const action = path.match(/^\/api\/v1\/conversations\/\d+\/(handoff|messages)$/)
    if (request.method() === 'POST' && action) actions.push(action[1]!)
  })
  const call = page.getByRole('button', { name: 'Позвать оператора' })
  await call.click()
  const waiting = page.getByText(/^Ожидает оператора · № \d+$/)
  await expect(waiting).toBeVisible()
  const ticket = await waiting.innerText()
  await expect(call).toHaveCount(0)
  await page.reload()
  await expect(waiting).toHaveText(ticket)
  expect(actions).toEqual(['handoff'])
  await page.getByRole('button', { name: 'Завершить' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('Ожидание оператора будет отменено')
  await dialog.getByRole('button', { name: 'Завершить' }).click()
  await expect(page.getByLabel('Ваш вопрос')).toHaveCount(0)
})

test('UC-05 в двух браузерных сессиях от первого вопроса до закрытия оператором', async ({
  page,
  browser,
}) => {
  const password = process.env.OPERATOR_PASSWORD
  test.skip(!password, 'Задайте OPERATOR_PASSWORD для изолированного стенда')
  test.setTimeout(60000)
  const question =
    'Как узнать ИНН? Какие документы нужны для вычета? Почему мне не перечислили деньги по заявлению?'
  await page.getByLabel('Ваш вопрос').fill(question)
  await page.getByLabel('Ваш вопрос').press('Enter')
  const waiting = page.getByText(/^Ожидает оператора · № \d+$/)
  await expect(waiting).toBeVisible({ timeout: 15000 })
  const id = (await waiting.innerText()).split('№ ')[1]!
  await expect(page.getByRole('log').getByRole('link', { name: /Узнать ИНН/i })).toBeVisible({
    timeout: 15000,
  })
  await expect(page.getByRole('button', { name: 'За обучение' })).toBeVisible()
  await page.getByLabel('Ваш вопрос').fill('За своё обучение в 2025 году')
  await page.getByLabel('Ваш вопрос').press('Enter')
  await expect(page.getByRole('log').getByRole('link', { name: /обучени/i })).toBeVisible({
    timeout: 15000,
  })
  await expect(waiting).toHaveText('Ожидает оператора · № ' + id)

  const operator = await browser.newPage()
  try {
    await operator.goto(new URL('/operator', page.url()).href)
    await operator.getByLabel('Имя').fill('Анна')
    await operator.getByLabel('Пароль').fill(password!)
    await operator.getByRole('button', { name: 'Войти' }).click()
    await expect(operator.getByLabel('Поиск по обращениям')).toBeVisible()
    await operator.getByLabel('Поиск по обращениям').fill('№ ' + id)
    const ticket = operator.getByRole('button', { name: '№ ' + id + ' ·', exact: false })
    await ticket.click()
    await expect(operator.getByRole('article')).toHaveCount(3)
    await operator.getByRole('button', { name: 'Взять в работу' }).click()
    await expect(page.getByText(/Оператор подключён · Анна/)).toBeVisible()
    await expect(operator.getByRole('button', { name: 'Завершить' })).toBeDisabled()
    const first = operator.getByRole('article').first()
    await first.getByLabel('Приоритет').selectOption('HIGH')
    await first
      .getByLabel('Рабочий текст')
      .fill('Откройте сервис ФНС по ссылке. Подскажите, когда вы подали заявление?')
    await first.getByRole('button', { name: 'Сохранить' }).click()
    await expect(first.getByText('Исходное решение помощника')).toBeVisible()
    await first.getByRole('button', { name: 'Вставить в ответ' }).click()
    await operator.getByLabel('Отправить ответ').click()
    await expect(page.getByText(/Подскажите, когда вы подали заявление/)).toHaveCount(1)
    await expect(operator.getByRole('button', { name: 'Завершить' })).toBeEnabled()
    await page.getByLabel('Ваш вопрос').fill('В октябре.')
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()
    await expect(operator.getByText('В октябре.')).toBeVisible()
    await operator.getByRole('button', { name: 'Завершить' }).click()
    await operator.getByRole('dialog').getByRole('button', { name: 'Завершить' }).click()
    await expect(page.getByLabel('Ваш вопрос')).toHaveCount(0)
    await expect(page.getByText('Оператор завершил обращение. Диалог закрыт.')).toBeVisible()
  } finally {
    await operator.close()
  }
})

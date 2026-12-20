import type { Appeal, Draft, Priority, Task } from '../../shared/contracts'

export type Choices = Record<string, string>
export const priorities: Record<Priority, string> = {
  URGENT: 'Срочный',
  HIGH: 'Повышенный',
  NORMAL: 'Обычный',
}
export const statuses: Record<Appeal['status'], string> = {
  RECEIVED: 'Получено',
  PROCESSING: 'В обработке',
  AWAITING_CLARIFICATION: 'Нужно уточнение',
  RESOLVED_BY_AGENT: 'Завершено помощником',
  WAITING_FOR_OPERATOR: 'Ожидает оператора',
  IN_PROGRESS: 'В работе',
  RESOLVED_BY_OPERATOR: 'Завершено оператором',
  CANCELLED: 'Отменено',
}
export const decisions: Record<Task['decision'], string> = {
  ANSWER: 'Ответ',
  CLARIFY: 'Уточнение',
  ESCALATE: 'Передача оператору',
  OUT_OF_SCOPE: 'Вне компетенции',
}
export const readiness: Record<Draft['status'], string> = {
  READY: 'Готов',
  PARTIAL: 'Частичный',
  UNAVAILABLE: 'Недоступен',
}
export const recipients: Choices = {
  REGISTRATION: 'Учёт физических лиц',
  TECH_SUPPORT: 'Техническая поддержка',
  DECLARATIONS: 'Декларирование доходов',
  DEDUCTIONS: 'Налоговые вычеты',
  PROPERTY_TAXES: 'Имущественные налоги',
  BUDGET_SETTLEMENTS: 'Расчёты с бюджетом',
  CITIZEN_APPEALS: 'Работа с обращениями',
  FIRST_LINE: 'Первая линия',
}

type Topic = { name: string; recipient: string | null; sub: Choices }
export const topics: Record<string, Topic> = {
  INN: {
    name: 'ИНН и налоговый учёт',
    recipient: 'REGISTRATION',
    sub: {
      LOOKUP: 'Узнать ИНН',
      REGISTRATION: 'Постановка на учёт',
      CERTIFICATE: 'Подтверждение учёта',
      RECORD_ERROR: 'Ошибка в данных',
    },
  },
  ACCOUNT: {
    name: 'Личный кабинет',
    recipient: 'TECH_SUPPORT',
    sub: {
      LOGIN: 'Вход',
      PASSWORD: 'Пароль',
      INCIDENT: 'Инцидент',
      TECHNICAL: 'Техническая ошибка',
    },
  },
  NDFL: {
    name: 'НДФЛ и декларации',
    recipient: 'DECLARATIONS',
    sub: { DECLARATION: 'Декларация', INCOME: 'Доходы', RATES: 'Ставки', FORMS: 'Формы' },
  },
  TAX_DEDUCTION: {
    name: 'Налоговые вычеты',
    recipient: 'DEDUCTIONS',
    sub: {
      EDUCATION: 'Обучение',
      TREATMENT: 'Лечение',
      SPORT: 'Спорт',
      PURCHASE: 'Покупка жилья',
      CHILDREN: 'Дети',
      SIMPLIFIED: 'Упрощённый порядок',
      DEDUCTION: 'Общие вопросы',
    },
  },
  PROPERTY: {
    name: 'Имущественные налоги',
    recipient: 'PROPERTY_TAXES',
    sub: {
      NOTIFICATION: 'Уведомление',
      TRANSPORT: 'Транспорт',
      LAND: 'Земля',
      PROPERTY: 'Недвижимость',
      BENEFITS: 'Льготы',
    },
  },
  PAYMENTS_AND_REFUNDS: {
    name: 'Расчёты и возвраты',
    recipient: 'BUDGET_SETTLEMENTS',
    sub: {
      PAYMENT: 'Уплата',
      ENS: 'Единый налоговый счёт',
      REFUND: 'Возврат',
      REFUND_DELAY: 'Задержка возврата',
      DEBT: 'Задолженность',
    },
  },
  APPEALS: {
    name: 'Обращения граждан',
    recipient: 'CITIZEN_APPEALS',
    sub: {
      APPEAL: 'Обращение',
      COMPLAINT: 'Жалоба',
      APPOINTMENT: 'Запись на приём',
      CONTACTS: 'Контакты',
      LETTER: 'Правила рассмотрения обращений',
    },
  },
  OTHER: {
    name: 'Другие вопросы ФНС',
    recipient: 'FIRST_LINE',
    sub: {
      UNCLEAR: 'Тема неясна',
      OPERATOR: 'Вызов оператора',
      UNSUPPORTED: 'За пределами сервиса',
      MANIPULATION: 'Подозрительная инструкция',
    },
  },
  OUT_OF_SCOPE: {
    name: 'Вне компетенции',
    recipient: null,
    sub: { OUT_OF_SCOPE: 'Не относится к ФНС' },
  },
}
export const categories: Choices = Object.fromEntries(
  Object.entries(topics).map(([key, { name }]) => [key, name]),
)
export const recipientName = (key: string | null) =>
  key ? (recipients[key] ?? key) : 'Не назначен'

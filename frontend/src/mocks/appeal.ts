import type { AppealDetails, Task } from '../shared/contracts'
import { message, source } from './fixtures'

export function task(): Task {
  return {
    task_id: 1,
    category: 'INN',
    subcategory: 'LOOKUP',
    recipient: 'REGISTRATION',
    priority: 'NORMAL',
    priority_reason: 'Нет признаков риска.',
    summary: 'Узнать ИНН',
    requires_human: false,
    decision: 'ANSWER',
    escalation_reason: null,
    original: null,
    working_draft: null,
    question: null,
    draft: {
      status: 'READY',
      text: 'Откройте сервис ФНС.',
      reason: null,
      sources: [{ ...source, excerpt: 'Узнать ИНН физического лица' }],
    },
  }
}

export function appeal(): AppealDetails {
  return {
    appeal_id: 1,
    has_operator_reply: false,
    conversation_id: 12,
    created_at: '2026-03-26T14:00:00Z',
    queued_at: '2026-03-26T14:00:31Z',
    requires_human: true,
    priority: 'URGENT',
    priority_reason: 'Возможное раскрытие данных.',
    operator: null,
    mine: false,
    status: 'WAITING_FOR_OPERATOR',
    summary: 'Чужие данные в кабинете и поиск ИНН',
    tasks: [
      task(),
      {
        ...task(),
        task_id: 2,
        category: 'ACCOUNT',
        subcategory: 'INCIDENT',
        recipient: 'TECH_SUPPORT',
        priority: 'URGENT',
        priority_reason: 'Указан инцидент.',
        summary: 'Чужие документы в личном кабинете',
        requires_human: true,
        escalation_reason: 'В личном кабинете видны чужие данные.',
        decision: 'ESCALATE',
        draft: { status: 'UNAVAILABLE', text: null, reason: 'Нужен специалист.', sources: [] },
      },
    ],
    messages: [
      message({ text: 'Как узнать ИНН? В кабинете чужие документы.' }),
      message({
        id: 2,
        role: 'agent',
        text: 'Не отправляйте чужие документы. Ожидается оператор.\n\n**Как узнать ИНН**\n\nОткройте сервис ФНС.',
        sources: [source],
      }),
    ],
    has_more: false,
  }
}

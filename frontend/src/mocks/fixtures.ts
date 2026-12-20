import type { Conversation, Message, Session, Source } from '../shared/contracts'

export const session: Session = {
  operator: null,
  demo: true,
  simulation_only: true,
  knowledge: { state: 'ready', detail: 'Готово' },
}

export const source: Source = {
  source_id: 'fns1',
  title: 'ФНС России · Узнать ИНН',
  url: 'https://service.nalog.ru/inn.do',
  section: 'ИНН',
  version: '1',
}

export function conversation(patch: Partial<Conversation> = {}): Conversation {
  return {
    id: 12,
    title: 'Как узнать ИНН',
    updated_at: new Date().toISOString(),
    unread: false,
    status: 'chat',
    stage: null,
    appeal_id: 1,
    operator: null,
    ...patch,
  }
}

export function message(patch: Partial<Message> = {}): Message {
  return {
    id: 1,
    role: 'citizen',
    text: 'Как узнать свой ИНН?',
    author: null,
    created_at: new Date().toISOString(),
    choices: [],
    sources: [],
    helpful: null,
    ...patch,
  }
}

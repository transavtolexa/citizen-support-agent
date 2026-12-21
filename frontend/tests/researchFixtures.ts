import type { Answer, Item, Materials } from '../src/features/research/work'

export const url = 'https://service.nalog.ru/inn.do'
export const materials: Materials = {
  routes: {
    INN: { recipient: 'REGISTRATION', subcategories: ['LOOKUP'] },
    OUT_OF_SCOPE: { recipient: null, subcategories: ['OUT_OF_SCOPE'] },
  },
  guide: 'Работайте самостоятельно.',
  documents: [
    {
      code: 'sample',
      title: 'Пример источника',
      section: 'Раздел',
      url,
      excerpt: 'Пример зафиксированного текста.',
    },
  ],
}
export const item: Item = {
  id: 'a',
  active: 0,
  turns: [],
  user: 'Тестовый вопрос',
  draft: null,
  paused: false,
  dispute: false,
}
const answer: Answer = {
  task_id: 4,
  category: 'INN',
  subcategory: 'LOOKUP',
  recipient: 'REGISTRATION',
  priority: 'NORMAL',
  priority_reason: 'Справочный запрос',
  decision: 'ANSWER',
  escalation_reason: null,
  summary: 'Пример задачи',
  reply: 'Тестовая реплика',
  sources: [url],
}
export const reference = {
  prompt: item.user!,
  tasks: [
    {
      ...answer,
      intent: 'Первая цель',
      clarify: [],
      facts: ['Тестовый факт'],
      evidence: { sample: 'Раздел' },
    },
  ],
}
export const review: Item = {
  ...item,
  user: undefined,
  reference,
  turns: [{ user: item.user!, tasks: [answer] }],
}

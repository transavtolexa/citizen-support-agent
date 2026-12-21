import type { Progress, Role } from './api'
import type { Classification, Task } from '../../shared/contracts'

type Route = Omit<Classification, 'priority'> & {
  priority: string
  priority_reason: string
  decision: string
  escalation_reason: string | null
}
export type Answer = Route & { task_id: number; summary: string; reply: string; sources: string[] }
export type Goal = Route & {
  intent: string
  initial_category?: string | null
  clarify: { slot: string; reply: string }[]
  facts: string[]
  evidence: Record<string, string>
}
export type Decision = Task['decision']
export type Materials = {
  guide: string
  routes: Record<string, { recipient: string | null; subcategories: string[] }>
  documents: { code: string; section: string; title: string; url: string; excerpt: string }[]
}
export type Assessment = Record<string, boolean>
export type Match = AssessmentDraft & { task: number | null }
type AssessmentDraft = { checks: Assessment; notes: string }
export type Draft = Partial<AssessmentDraft> & {
  tasks?: Answer[]
  matches?: Match[]
  useful?: string
  specialist?: string
  disputed?: boolean
}
export type Item = {
  id: string
  paused: boolean
  draft: Draft | null
  active: number
  dispute: boolean
  user?: string
  reference?: { prompt: string; tasks: Goal[] }
  turns: { user: string; tasks: Answer[] }[]
}
export type Work = Progress & { current: Item | null }

export function emptyTask(id: number): Answer {
  return {
    task_id: id,
    category: '',
    subcategory: '',
    priority: '',
    priority_reason: '',
    recipient: null,
    summary: '',
    reply: '',
    sources: [],
    decision: '',
    escalation_reason: null,
  }
}

export function initialDraft(item: Item, role: Role): Draft {
  if (item.draft && Object.keys(item.draft).length) return item.draft
  if (role === 'manual') {
    const previous = item.turns.at(-1)?.tasks
    // Keep the original task numbers and completed answers across clarification rounds.
    return {
      tasks: previous?.map((task) =>
        task.decision === 'CLARIFY' ? { ...task, reply: '', decision: '' } : task,
      ) ?? [emptyTask(1)],
    }
  }
  if (role === 'review')
    return { matches: item.reference?.tasks.map(() => ({ task: null, checks: {}, notes: '' })) }
  return {}
}

export function submission(role: Role, draft: Draft) {
  const notes = draft.notes?.trim() || null
  if (role === 'manual') return { tasks: draft.tasks }
  if (role === 'audit') return { ...draft.checks, notes }
  const matches = draft.matches?.flatMap(({ task, checks, notes }, index) =>
    task ? [{ goal: index + 1, task_id: task, ...checks, notes: notes.trim() || null }] : [],
  )
  return {
    matches,
    solved: draft.checks?.solved,
    useful_turn: Number(draft.useful) || null,
    specialist_seconds: draft.specialist ? Number(draft.specialist) : null,
    notes,
    disputed: !!draft.disputed,
  }
}

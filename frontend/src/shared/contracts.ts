export interface Session {
  operator: string | null
  demo: boolean
  simulation_only: boolean
  knowledge: { state: string; detail: string }
}

export interface Page<T> {
  items: T[]
  total: number
}

export interface Conversation {
  id: number
  title: string
  updated_at: string
  unread: boolean
  status: 'chat' | 'question' | 'waiting' | 'active' | 'closed'
  stage: 'analyzing' | 'searching' | 'verifying' | 'failed' | null
  appeal_id: number | null
  operator: string | null
}

export interface Source {
  source_id: string
  title: string
  url: string
  section: string
  version: string
  excerpt?: string
}

export interface Message {
  id: number
  role: 'citizen' | 'agent' | 'operator' | 'system'
  author: string | null
  text: string
  created_at: string
  sources: Source[]
  choices: string[]
  helpful: boolean | null
}

export interface History {
  conversation: Conversation
  items: Message[]
  has_more: boolean
}

export interface Update {
  type: string
  conversation_id: number
  appeal_id: number | null
}

export interface Draft {
  status: 'UNAVAILABLE' | 'PARTIAL' | 'READY'
  text: string | null
  reason: string | null
  sources: Source[]
}

export type Priority = 'NORMAL' | 'HIGH' | 'URGENT'
export type Classification = {
  category: string
  subcategory: string
  priority: Priority
  recipient: string | null
}
export type TaskEdit = Classification & { working_draft: string | null }

export interface Task extends TaskEdit {
  task_id: number
  summary: string
  priority_reason: string
  decision: 'ANSWER' | 'CLARIFY' | 'ESCALATE' | 'OUT_OF_SCOPE'
  requires_human: boolean
  escalation_reason: string | null
  draft: Draft
  question: string | null
  original: (Classification & { draft: Draft; priority_reason: string }) | null
}

export interface Appeal {
  appeal_id: number
  conversation_id: number
  summary: string
  priority: Priority
  priority_reason: string
  status:
    | 'RECEIVED'
    | 'PROCESSING'
    | 'AWAITING_CLARIFICATION'
    | 'RESOLVED_BY_AGENT'
    | 'WAITING_FOR_OPERATOR'
    | 'IN_PROGRESS'
    | 'RESOLVED_BY_OPERATOR'
    | 'CANCELLED'
  requires_human: boolean
  created_at: string
  queued_at: string | null
  operator: string | null
  mine: boolean
  tasks: Task[]
}

export interface AppealDetails extends Appeal {
  has_operator_reply: boolean
  messages: Message[]
  has_more: boolean
}

import { create } from 'zustand'
import type { TaskEdit, Source } from '../../shared/contracts'

interface Reply {
  text: string
  sources: Source[]
}
interface DraftState {
  replies: Record<number, Reply>
  edits: Record<string, TaskEdit>
}

const empty: DraftState = { replies: {}, edits: {} }
const blank: Reply = { text: '', sources: [] }
const useDrafts = create<DraftState>(() => empty)
export const clearDrafts = () => useDrafts.setState(empty)
export function useReply(id: number) {
  return useDrafts((s) => s.replies[id] ?? blank)
}
export function changeReply(id: number, patch: Partial<Reply>) {
  useDrafts.setState(({ replies }) => ({
    replies: { ...replies, [id]: { ...blank, ...replies[id], ...patch } },
  }))
}
export function insertDraft(id: number, draft: string, links: Source[]) {
  const reply = useDrafts.getState().replies[id] ?? blank
  const text = [reply.text, draft].filter(Boolean).join('\n\n')
  if (text.length > 4000) return false
  const sources = [
    ...new Map([...reply.sources, ...links].map((source) => [source.source_id, source])).values(),
  ]
  changeReply(id, { text, sources })
  return true
}

export function useEdit(key: string) {
  const edit = useDrafts((state) => state.edits[key])
  function setEdit(value?: TaskEdit) {
    useDrafts.setState((state) => {
      const edits = { ...state.edits }
      if (value) edits[key] = value
      else delete edits[key]
      return { edits }
    })
  }
  return { edit, setEdit }
}

export function clearAppeal(id: number) {
  useDrafts.setState((state) => {
    const replies = { ...state.replies }
    delete replies[id]
    const edits = Object.fromEntries(
      Object.entries(state.edits).filter(([key]) => !key.startsWith(id + ':')),
    )
    return { edits, replies }
  })
}

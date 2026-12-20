import { useRef, useEffect } from 'react'
import { useNavigate } from 'react-router'
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { command, get, queryString } from '../../shared/api'
import type { Conversation, History } from '../../shared/contracts'
import { useUI } from '../../app/store'

type Action = 'messages' | 'cancel' | 'close' | 'handoff' | 'retry'

export function useChat(id: number) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const key = 'chat:' + id
  const setDraft = useUI((s) => s.setDraft)
  const history = useInfiniteQuery({
    queryKey: ['history', id],
    enabled: !!id,
    staleTime: 0,
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam, signal }) =>
      get<History>(
        '/conversations/' + id + '/messages' + queryString({ before: pageParam, limit: 100 }),
        signal,
      ),
    getNextPageParam: (page) => (page.has_more ? page.items[0]?.id : undefined),
    refetchInterval: ({ state }) => {
      const stage = state.data?.pages[0]?.conversation.stage
      return stage && stage !== 'failed' ? 8000 : false
    },
  })
  const current = history.data?.pages[0]
  const conversation = current?.conversation
  const newest = current?.items.at(-1)?.id
  const active = useRef(false)

  useEffect(() => {
    active.current = true
    useUI.setState({ lastChat: id || null })
    return () => {
      active.current = false
    }
  }, [id])

  useEffect(() => {
    if (!newest || !conversation?.unread) return
    const mark = () => {
      if (document.visibilityState !== 'visible') return
      void command('/conversations/' + id + '/read', { message_id: newest })
        .then(() => client.invalidateQueries({ queryKey: ['conversations'] }))
        .catch(() => {
          /* Recheck on tab activation. */
        })
    }
    mark()
    document.addEventListener('visibilitychange', mark)
    return () => document.removeEventListener('visibilitychange', mark)
  }, [newest, id, conversation?.unread, client])

  // First message takes two requests. Reuse both keys after a lost acknowledgement.
  const createKey = useRef(crypto.randomUUID())
  const created = useRef(id)
  const mutation = useMutation({
    mutationFn: async ({ action, text, uuid }: { action: Action; text?: string; uuid: string }) => {
      if (!created.current) {
        const chat = await command<Conversation>('/conversations', {}, createKey.current)
        created.current = chat.id
      }
      await command('/conversations/' + created.current + '/' + action, text ? { text } : {}, uuid)
      return created.current
    },
    onSuccess: (chatId, { action, text }) => {
      if (action === 'close' || (text && useUI.getState().drafts[key]?.trim() === text))
        setDraft(key, '')
      if (active.current && !id) void navigate('/chat/' + chatId)
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: ['conversations'] })
      void client.invalidateQueries({ queryKey: ['history', created.current] })
    },
  })
  function perform(action: Action, text?: string) {
    if (mutation.isPending) return
    const last = mutation.variables
    const same = mutation.isError && last?.action === action && last.text === text
    mutation.mutate({ action, text, uuid: same ? last.uuid : crypto.randomUUID() })
  }
  return {
    conversation,
    history,
    messages: history.data?.pages.toReversed().flatMap((page) => page.items) ?? [],
    mutation,
    perform,
    checkStatus: created.current
      ? () => {
          if (created.current && !id) void navigate('/chat/' + created.current)
          else if (id) void history.refetch()
        }
      : undefined,
  }
}

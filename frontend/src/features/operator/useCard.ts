import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import type { AppealDetails } from '../../shared/contracts'
import { command, get, queryString } from '../../shared/api'

export function useCard(id: number) {
  return useInfiniteQuery({
    queryKey: ['appeal', id],
    staleTime: 0,
    initialPageParam: undefined as number | undefined,
    queryFn: ({ signal, pageParam }) =>
      get<AppealDetails>(
        '/operator/appeals/' + id + queryString({ limit: 100, before: pageParam }),
        signal,
      ),
    getNextPageParam: (page) => (page.has_more ? page.messages[0]?.id : undefined),
  })
}

type Change = {
  action: 'claim' | 'resolve' | 'messages' | `tasks/${number}`
  body?: object
  key: string
}
export function useChange(id: number) {
  const client = useQueryClient()
  const mutation = useMutation({
    mutationFn: ({ action, body, key }: Change) =>
      command(
        '/operator/appeals/' + id + '/' + action,
        body,
        key,
        action.startsWith('tasks/') ? 'PATCH' : 'POST',
      ),
    onSettled: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ['appeal', id] }),
        client.invalidateQueries({ queryKey: ['registry'] }),
      ])
      void client.invalidateQueries({ queryKey: ['conversations'] })
      void client.invalidateQueries({ queryKey: ['history'] })
    },
  })
  function submit(action: Change['action'], body: object = {}, onSuccess?: () => void) {
    if (mutation.isPending) return
    const prev = mutation.variables
    const repeat =
      mutation.isError &&
      prev?.action === action &&
      JSON.stringify(prev.body) === JSON.stringify(body)
    mutation.mutate({ action, body, key: repeat ? prev.key : crypto.randomUUID() }, { onSuccess })
  }
  return { submit, pending: mutation.isPending, error: mutation.error, saved: mutation.isSuccess }
}

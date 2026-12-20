import { useEffect, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { apiPrefix } from './api'
import type { Update } from './contracts'

// Events are hints. Re-fetch authoritative state on reconnect and ignore duplicate IDs.
export function useUpdates(operator = false) {
  const client = useQueryClient()
  const [reconnecting, setReconnecting] = useState(false)
  useEffect(() => {
    const channel = new EventSource(apiPrefix + (operator ? '/operator/events' : '/events'))
    const list = operator ? 'registry' : 'conversations'
    const detail = operator ? 'appeal' : 'history'
    let previous = ''
    function refresh() {
      void client.invalidateQueries({ queryKey: [list] })
      void client.invalidateQueries({ queryKey: [detail] })
    }
    // Coalesce bursts from one transaction before refreshing active views.
    const changed = new Set<number>()
    let refreshList = false
    let flush: number | undefined
    const timer = window.setInterval(() => {
      if (channel.readyState !== EventSource.OPEN) refresh()
    }, 10000)
    channel.onopen = () => {
      setReconnecting(false)
      refresh()
    }
    channel.onerror = () => {
      setReconnecting(true)
      void client.invalidateQueries({ queryKey: ['session'] })
    }
    channel.onmessage = (event) => {
      if (event.lastEventId && event.lastEventId === previous) return
      previous = event.lastEventId
      let update: Update
      try {
        update = JSON.parse(event.data)
      } catch {
        refresh()
        return
      }
      if (typeof update?.type !== 'string') {
        refresh()
        return
      }
      const id = operator ? update.appeal_id : update.conversation_id
      if (id) changed.add(id)
      refreshList ||= !update.type.startsWith('agent.')
      if (!flush)
        flush = window.setTimeout(() => {
          if (refreshList) void client.invalidateQueries({ queryKey: [list] })
          for (const key of changed) void client.invalidateQueries({ queryKey: [detail, key] })
          changed.clear()
          refreshList = false
          flush = undefined
        }, 80)
    }
    return () => {
      window.clearTimeout(flush)
      channel.close()
      window.clearInterval(timer)
    }
  }, [client, operator])
  return reconnecting
}

export function useSearch(text: string) {
  const [value, setValue] = useState(text)
  useEffect(() => {
    const timeout = setTimeout(() => setValue(text.trim()), 250)
    return () => clearTimeout(timeout)
  }, [text])
  return value
}

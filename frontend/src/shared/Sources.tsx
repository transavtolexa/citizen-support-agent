import { ArrowUpRight, BookOpen } from 'lucide-react'
import type { Source } from './contracts'

const officialHosts = new Set([
  'www.nalog.gov.ru',
  'nalog.gov.ru',
  'service.nalog.ru',
  'data.nalog.ru',
  'lkfl2.nalog.ru',
  'lkfl.nalog.ru',
  'order.nalog.ru',
])

// Reference links must remain direct, even when the answer contains Markdown.
export function officialUrl(value: string) {
  try {
    const url = new URL(value)
    const validHost = officialHosts.has(url.hostname)
    if (validHost && url.protocol === 'https:' && !url.port && !url.username && !url.password)
      return url.href
  } catch {
    return undefined
  }
}

export function Sources({
  sources,
  showEvidence = false,
}: {
  sources: Source[]
  showEvidence?: boolean
}) {
  const links = new Map<string, Source>()
  for (const source of sources) {
    if (officialUrl(source.url)) links.set(showEvidence ? source.source_id : source.url, source)
  }
  if (!links.size) return null
  return (
    <div className="source">
      <div className="source-label">Источники</div>
      <ul>
        {[...links].map(([key, source]) => (
          <li key={key}>
            <a
              href={source.url}
              target="_blank"
              rel="noopener noreferrer"
              title={source.section || 'Откроется в новой вкладке'}
            >
              <BookOpen />
              <span>
                {source.title.startsWith('ФНС') ? source.title : 'ФНС России · ' + source.title}
              </span>
              <ArrowUpRight />
            </a>
            {showEvidence && (
              <div className="mb-3">
                <small>{[source.section, source.version].filter(Boolean).join(' · ')}</small>
                {source.excerpt && <blockquote>{source.excerpt}</blockquote>}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

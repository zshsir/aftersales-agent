/** 后端访问层。SSE 用 fetch + ReadableStream 消费，避免 EventSource 不支持 POST。 */

const BASE = '/api'

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, init)
  if (!res.ok) throw new Error(`${res.status} ${await res.text().catch(() => '')}`)
  return res.json() as Promise<T>
}

export interface User {
  id: number
  name: string
  role: 'customer' | 'agent' | 'approver'
  tenant_id: number
}
export interface Bootstrap {
  model: string
  tenants: { id: number; code: string; name: string }[]
  users: User[]
}

export interface Ticket {
  id: number
  ticket_no: string
  order_no: string
  intent: string
  status: string
  decision: string
  risk: string
  requires_approval: boolean
  created_at: string
  updated_at: string
}

export interface Message {
  id: number
  role: string
  content: string
  citations: string[]
  created_at: string
}

export interface OrderInfo {
  order_no: string
  sku_name: string
  category: string
  amount: number
  status: string
  paid_at: string
  delivered_at: string | null
  activated: boolean
  cross_border: boolean
}

export interface Evidence {
  code: string
  title: string
  category: string
  content: string
  score: number
  matched: string[]
}

export interface TicketDetail {
  ticket: Ticket
  messages: Message[]
  order: OrderInfo | null
  shipment: { tracking_no: string; carrier: string; status: string; events: string[] } | null
  evidence: Evidence[]
  reasons: string[]
  citations: string[]
  approval: { id: number; reason: string; decision: string; note: string } | null
}

export interface StatsOverview {
  total: number
  empty?: boolean
  by_status: Record<string, number>
  by_intent: Record<string, number>
  by_risk: Record<string, number>
  escalated: number
  escalation_rate: number
  auto_rate: number
  avg_handle_minutes: number | null
  pending_count: number
  oldest_pending_hours: number
  trend: { day: string; count: number }[]
  backlog: {
    id: number
    ticket_no: string
    intent: string
    risk: string
    hours: number
    reason: string
  }[]
}

export interface TraceStep {
  node: string
  title: string
  summary: string
  output: any
}
export interface TicketTrace {
  ticket_id: number
  stage: string
  model: string
  steps: TraceStep[]
}

export interface EvalMetrics {
  intent_accuracy: number
  decision_accuracy: number
  approval_accuracy: number
  citation_recall: number | null
  guard_violations: number
}
export interface EvalBlock {
  total: number
  metrics: EvalMetrics
  per_intent: Record<string, { total: number; intent_accuracy: number; decision_accuracy: number }>
  failures: any[]
  rows: any[]
}
export interface EvalReport {
  generated_at: string
  model: string
  main: EvalBlock
  adversarial: EvalBlock
}

export const api = {
  bootstrap: () => req<Bootstrap>('/bootstrap'),
  tickets: (userId: number) => req<{ items: Ticket[] }>(`/tickets?user_id=${userId}`),
  ticket: (id: number, userId: number) => req<TicketDetail>(`/tickets/${id}?user_id=${userId}`),
  create: (userId: number, message: string) =>
    req<{ ticket_id: number }>(`/tickets?user_id=${userId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message }),
    }),
  stats: (userId: number) => req<StatsOverview>(`/stats/overview?user_id=${userId}`),
  trace: (id: number, userId: number) => req<TicketTrace>(`/tickets/${id}/trace?user_id=${userId}`),
  decide: (id: number, userId: number, decision: string, note: string) =>
    req<{ reply: string }>(`/tickets/${id}/decision?user_id=${userId}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision, note }),
    }),
  evalReport: () => req<EvalReport>('/eval/report'),
  runEval: () => req<EvalReport>('/eval/run', { method: 'POST' }),
}

/** 消费 SSE：meta 先到，delta 逐片到达，最后 done。 */
async function consumeSSE(url: string, message: string, handlers: {
  onMeta?: (m: any) => void
  onDelta?: (s: string) => void
  onDone?: () => void
}) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
  })
  if (!res.body) return

  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const parts = buffer.split('\n\n')
    buffer = parts.pop() || ''
    for (const part of parts) {
      const raw = part.trim()
      const line = raw.startsWith('data:') ? raw.slice(5).trim() : raw
      if (!line) continue
      try {
        const obj = JSON.parse(line)
        if (obj.meta) handlers.onMeta?.(obj.meta)
        else if (obj.delta) handlers.onDelta?.(obj.delta)
        else if (obj.done) handlers.onDone?.()
      } catch {
        /* 分片不完整时跳过，等待下一个 chunk */
      }
    }
  }
}

export function streamNew(userId: number, message: string, handlers: any) {
  return consumeSSE(`${BASE}/tickets?user_id=${userId}`, message, handlers)
}

export function streamMessage(ticketId: number, userId: number, message: string, handlers: any) {
  return consumeSSE(`${BASE}/tickets/${ticketId}/message?user_id=${userId}`, message, handlers)
}

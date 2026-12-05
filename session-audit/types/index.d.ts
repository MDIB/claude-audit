export type AuditStatus = 'ok' | 'error' | 'blocked' | 'interrupted' | 'pending' | 'unknown'

export type AuditRow = {
  id: string
  toolUseId: string | null
  at: string | null
  dir: string
  log: string | null
  description: string
  command: string
  /** The command laid out for reading (scripts/bash_pretty.py); same meaning as `command`. */
  pretty: string
  agent: string | null
  background: boolean
  why: string
  earlier: string
  audited: boolean
  inTranscript: boolean
  status: AuditStatus
  output: string
  outputLines: number
}

export type AuditAgent = { id: string; type: string; description: string }

export type AuditData = {
  sid: string
  rows: AuditRow[]
  stats: { total: number; audited: number; unaudited: number; errors: number; agents: number }
  agents: Record<string, AuditAgent>
  loadedAt: number
  error?: string
}

export type AuditFilter = 'all' | 'errors' | 'gaps' | 'agents'

export type AuditView = {
  filter: AuditFilter
  query: string
  selected: string | null
  limit: number
}

export type ThreadTurn = {
  q: string
  a?: string
  state: 'pending' | 'done' | 'failed'
  note?: string
}

export type Threads = Record<string, ThreadTurn[]>

declare module 'claude-code' {
  interface PluginState {
    'session-audit': {
      data: Shaped<AuditData | null>
      view: Shaped<AuditView>
      threads: Shaped<Threads>
      loading: boolean
    }
  }
}

// Transport-independent request facts shared by the terminal and desktop.
export type RunningRequest = {
  request_id: string
  pid?: number
  task_id?: string
  state?: string
  pc?: string
  text?: string
  instance_id?: string
}

export type KernelSnapshot = {
  epoch: string
  seq?: number
  workspace: string
  model?: { capability?: string }
  processes?: Array<{
    pid: number
    instance_id: string
    capability: string
    ready: boolean
    service?: boolean
  }>
  running?: RunningRequest[]
  history?: Record<string, { items?: Array<{ kind: string; content: string }> }>
}

export function snapshotRequests(data: KernelSnapshot) {
  const processes = (data.processes ?? []).filter(p => p.ready && !p.service)
  const running = new Map<string, RunningRequest>()
  for (const row of data.running ?? []) {
    if (!row.request_id) continue
    const process = processes.find(p => p.pid === row.pid)
    if (process && row.instance_id && process.instance_id !== row.instance_id) continue
    running.set(row.request_id, row)
  }
  return { processes, running }
}

export function historyTurns(page: NonNullable<KernelSnapshot['history']>[string]) {
  return (page.items ?? [])
    .filter(row => ['user', 'model', 'other'].includes(row.kind))
    .map(row => ({
      role: row.kind === 'model' ? 'assistant' as const : 'user' as const,
      text: String(row.content)
    }))
}

export function progressText(data: Record<string, unknown>): string {
  return typeof data.text === 'string' ? data.text : ''
}

export function requestPosition(turns: { requestId?: string }[], requestId?: string): number {
  if (requestId) {
    for (let i = turns.length - 1; i >= 0; i--) {
      if (turns[i].requestId === requestId) return i + 1
    }
  }
  return turns.length
}

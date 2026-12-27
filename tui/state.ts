// Local presentation facts; no transport is attached.
import { historyTurns, progressText, requestPosition, snapshotRequests, type KernelSnapshot, type RunningRequest } from './requests.js'

export type ViewEvent = { kind: string; data: Record<string, unknown>; instance_id?: string; request_id?: string; turn_id?: string; pid?: number; seq?: number; version?: number }

export type UiTurn = {
  role: 'assistant' | 'error' | 'system' | 'user'
  source?: string
  stream?: boolean
  text: string
  turnId?: string
  requestId?: string
  reasoning?: string
}

export type UiProcess = {
  instanceId?: string
  id: string
  capability: string
  activity: 'waiting' | 'busy' | 'away'
}

export type UiState = {
  epoch?: string
  snapshotSeq?: number
  running: Map<string, RunningRequest>
  turnRequests: Map<string, string>
  completedRequests: Set<string>
  cwd: string
  clerk: 'here' | 'away'
  failedRequests: Set<string>
  processes: UiProcess[]
  status: 'ready' | 'running'
  turns: UiTurn[]
  activeTurns: Set<string>
}

export function initialUiState(cwd: string): UiState {
  return {
    activeTurns: new Set(),
    running: new Map(),
    turnRequests: new Map(),
    completedRequests: new Set(),
    clerk: 'away',
    cwd,
    failedRequests: new Set(),
    processes: [],
    status: 'ready',
    turns: []
  }
}

export function cancellationTargets(state: UiState, target: string): string[] {
  const ids = [...state.activeTurns]
  if (target === 'all') return ids
  if (!target) return ids.length === 1 ? ids : []
  return ids.filter(id => id === target)
}

function restoreSnapshot(previous: UiState, data: KernelSnapshot): UiState {
  const state = previous.epoch === data.epoch ? previous : initialUiState(data.workspace)
  if (data.seq !== undefined && state.snapshotSeq !== undefined && data.seq < state.snapshotSeq) return state
  const { processes, running } = snapshotRequests(data)
  const turns: UiTurn[] = []
  for (const [source, page] of Object.entries(data.history ?? {})) {
    turns.push(...historyTurns(page).map(row => ({ ...row, source })))
  }
  for (const turn of state.turns) {
    const old = state.processes.find(p => p.id === turn.source)
    if (old?.instanceId && !processes.some(p => p.instance_id === old.instanceId)) continue
    const row = turn.requestId && running.get(turn.requestId)
    if (row) {
      turns.push({ ...turn, source: String(row.pid ?? turn.source ?? '') })
    } else if (!turn.stream && !state.activeTurns.has(turn.requestId ?? '') &&
               !(turn.source && data.history?.[turn.source])) {
      turns.push(turn)
    }
  }
  for (const row of running.values()) addQuestion(turns, row)
  return {
    ...state,
    epoch: data.epoch,
    snapshotSeq: data.seq,
    cwd: data.workspace,
    clerk: 'here',
    processes: processes.map(p => ({
      id: String(p.pid), instanceId: p.instance_id, capability: p.capability, activity: 'waiting'
    })),
    turns,
    running,
    turnRequests: new Map([...state.turnRequests].filter(([, id]) => running.has(id))),
    failedRequests: new Set(),
    completedRequests: new Set(),
    activeTurns: new Set(running.keys()),
    status: running.size ? 'running' : 'ready'
  }
}

function addQuestion(turns: UiTurn[], row: RunningRequest) {
  const requestId = row.request_id
  const source = String(row.pid ?? '')
  const index = turns.findIndex(turn => turn.requestId === requestId && turn.role === 'user')
  if (index >= 0) {
    turns[index] = { ...turns[index], source }
  } else if (row.text) {
    const first = turns.findIndex(turn => turn.requestId === requestId)
    turns.splice(first < 0 ? turns.length : first, 0, { role: 'user', source, requestId, text: row.text })
  }
}

export function reduceViewEvent(state: UiState, event: ViewEvent): UiState {
  if (event.kind === 'kernel.snapshot') return restoreSnapshot(state, event.data as KernelSnapshot)
  if (event.seq !== undefined && state.snapshotSeq !== undefined && event.seq <= state.snapshotSeq) return state
  const requestId = event.request_id || (event.turn_id && state.turnRequests.get(event.turn_id))
  const id = requestId || event.turn_id || ''
  const row = state.running.get(id)
  event = { ...event, request_id: requestId, pid: row?.pid ?? event.pid ?? undefined }
  if (id && state.completedRequests.has(id) && [
    'turn.started', 'turn.completed', 'command.completed', 'command.failed', 'action.failed',
    'model.delta', 'model.reasoning.delta', 'process.progress', 'capability.notice'
  ].includes(event.kind)) return state
  const next: UiState = {
    ...state,
    activeTurns: new Set(state.activeTurns),
    completedRequests: new Set(state.completedRequests),
    running: new Map(state.running),
    turnRequests: new Map(state.turnRequests),
    failedRequests: new Set(state.failedRequests),
    processes: state.processes.map(process => ({ ...process })),
    turns: [...state.turns]
  }
  if (['turn.completed', 'command.completed', 'command.failed', 'action.failed'].includes(event.kind)) {
    if (id) {
      next.activeTurns.delete(id)
      next.running.delete(id)
      for (const [turn, request] of next.turnRequests) {
        if (request === id) next.turnRequests.delete(turn)
      }
      next.completedRequests.add(id)
    }
    next.status = next.activeTurns.size ? 'running' : 'ready'
  }
  switch (event.kind) {
    case 'session.started':
      next.clerk = 'here'
      next.cwd = textOf(event.data.cwd) || next.cwd
      return next
    case 'session.closed':
      next.clerk = 'away'
      next.processes = []
      next.activeTurns.clear()
      next.running.clear()
      next.turnRequests.clear()
      next.status = 'ready'
      return next
    case 'process.started': {
      if (event.pid === undefined) return next
      const capability = textOf(event.data.capability)
      upsertProcess(next, String(event.pid), capability, 'waiting')
      const process = next.processes.find(p => p.id === String(event.pid))
      if (process) process.instanceId = event.instance_id
      appendSystem(next, `${capability || 'process'} started (pid ${event.pid})`)
      return next
    }
    case 'process.activity':
      if (event.pid === undefined) return next
      upsertProcess(
        next,
        String(event.pid),
        textOf(event.data.capability),
        activityOf(event.data.activity)
      )
      if (activityOf(event.data.activity) === 'away') {
        next.processes = next.processes.filter(process => process.id !== String(event.pid))
      }
      return next
    case 'process.closed':
      if (event.pid !== undefined) {
        next.processes = next.processes.filter(process => process.id !== String(event.pid))
      }
      return next
    case 'turn.started':
      if (id) {
        next.activeTurns.add(id)
        const request = {
          ...row, request_id: id, pid: event.pid, instance_id: event.instance_id,
          text: textOf(event.data.text) || row?.text
        }
        next.running.set(id, request)
        if (event.turn_id && requestId && event.turn_id !== requestId)
          next.turnRequests.set(event.turn_id, requestId)
        if (event.request_id) addQuestion(next.turns, request)
      }
      next.status = 'running'
      return next
    case 'model.delta':
    case 'model.reasoning.delta':
      appendStream(next, event)
      return next
    case 'turn.completed':
    case 'command.completed':
      if (event.kind === 'turn.completed' || event.pid !== undefined || state.activeTurns.has(id) ||
          (id && next.turns.some(turn => turn.stream && turn.requestId === id))) completeTurn(next, event)
      else showCommandValue(next, event)
      return next
    case 'command.failed':
    case 'action.failed':
      if (failureSeen(next, event)) return next
      finishError(next, event, errorText(event.data.error) || 'Connection action failed')
      return next
    case 'protocol.error':
    case 'diagnostic':
      appendNotice(next, event, 'error', textOf(event.data.message) || 'Invalid kernel event')
      return next
    case 'agent.error':
      appendNotice(next, event, 'error', textOf(event.data.text))
      return next
    case 'process.progress':
    case 'capability.notice':
      appendNotice(next, event, event.data.kind === 'agent.error' ? 'error' : 'system', progressText(event.data))
      return next
    default:
      return next
  }
}

function sourceOf(event: ViewEvent): string {
  if (event.pid !== undefined) return String(event.pid)
  return ''
}

function tags(event: ViewEvent) {
  return {
    ...(event.pid !== undefined ? { source: String(event.pid) } : {}),
    ...(event.request_id ? { requestId: event.request_id } : {})
  }
}

function insert(state: UiState, event: ViewEvent, turn: UiTurn) {
  state.turns.splice(requestPosition(state.turns, event.request_id), 0, { ...turn, ...tags(event) })
}

function completeTurn(state: UiState, event: ViewEvent): void {
  const error = event.data.error
  if (error) {
    finishError(state, event, errorText(error))
    return
  }
  const result = event.data.result
  const target = state.processes.find(p => p.id === String(event.pid))
  if (Array.isArray(result) && (target?.capability === 'context_scheduler' ||
      target?.capability === 'context_scheduler.linope_scheduler')) {
    insert(state, event, { role: 'system', text: '上下文查询结果\n' + JSON.stringify(result, null, 2) })
    return
  }
  const text = modelText(result)
  const index = streamingIndex(state, event)
  if (index >= 0) {
    const current = state.turns[index]
    state.turns[index] = {
      role: 'assistant', ...tags(event), text: text || current.text,
      ...(current.reasoning ? { reasoning: current.reasoning } : {})
    }
    return
  }
  if (text) insert(state, event, { role: 'assistant', text })
}

function appendStream(state: UiState, event: ViewEvent): void {
  const text = textOf(event.data.text)
  if (!text) return
  const index = streamingIndex(state, event)
  const current = index >= 0 ? state.turns[index] : undefined
  const field = event.kind === 'model.reasoning.delta' ? 'reasoning' : 'text'
  const turn: UiTurn = {
    ...current, role: 'assistant', text: current?.text ?? '', stream: true,
    ...(event.turn_id ? { turnId: event.turn_id } : {}),
    [field]: (current?.[field] ?? '') + text
  }
  if (index >= 0) state.turns[index] = turn
  else insert(state, event, turn)
}

function streamingIndex(state: UiState, event: ViewEvent): number {
  for (let index = state.turns.length - 1; index >= 0; index -= 1) {
    const turn = state.turns[index]
    if (turn?.role !== 'assistant' || !turn.stream) continue
    if (event.request_id || turn.requestId) {
      if (event.request_id === turn.requestId) return index
      continue
    }
    if (event.turn_id && turn.turnId) {
      if (turn.turnId === event.turn_id) return index
    } else if ((turn.source ?? '') === sourceOf(event)) return index
  }
  return -1
}

function finishError(state: UiState, event: ViewEvent, text: string) {
  const index = streamingIndex(state, event)
  if (index >= 0) state.turns[index] = { ...state.turns[index], stream: false }
  appendNotice(state, event, 'error', text)
}

function appendNotice(state: UiState, event: ViewEvent, role: 'error' | 'system', text: string) {
  if (text) insert(state, event, { role, text })
}

function appendSystem(state: UiState, text: string): void {
  if (text) state.turns.push({ role: 'system', text })
}

function failureSeen(state: UiState, event: ViewEvent): boolean {
  const requestId = event.request_id
  if (!requestId) return false
  if (state.failedRequests.has(requestId)) return true
  state.failedRequests.add(requestId)
  return false
}

function showCommandValue(state: UiState, event: ViewEvent): void {
  const command = textOf(event.data.command)
  if (command.startsWith('process start')) return
  const value = event.data.value
  if (value === undefined || value === null || value === 0) return
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  appendNotice(state, event, 'system', text)
}

function upsertProcess(
  state: UiState,
  id: string,
  capability: string,
  activity: UiProcess['activity']
): void {
  const found = state.processes.find(process => process.id === id)
  if (found) {
    if (capability) found.capability = capability
    found.activity = activity
  } else {
    state.processes.push({ activity, capability, id })
  }
}

function activityOf(value: unknown): UiProcess['activity'] {
  const activity = textOf(value)
  if (activity === 'working' || activity === 'busy') return 'busy'
  if (activity === 'sleeping' || activity === 'waiting') return 'waiting'
  return 'away'
}

function modelText(value: unknown): string {
  const payload = typeof value === 'string' ? parseJson(value) : value
  if (payload && typeof payload === 'object' && !Array.isArray(payload)) {
    const blocks = (payload as { blocks?: unknown }).blocks
    if (Array.isArray(blocks)) {
      return blocks
        .filter(
          (block): block is { type: string; text?: unknown } =>
            Boolean(block) && typeof block === 'object' && (block as { type?: unknown }).type === 'text'
        )
        .map(block => textOf(block.text))
        .filter(Boolean)
        .join('\n')
    }
  }
  if (typeof value === 'string') return value
  return value === undefined || value === null ? '' : JSON.stringify(value)
}

function parseJson(value: string): unknown {
  try {
    return JSON.parse(value)
  } catch {
    return value
  }
}

function textOf(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function errorText(value: unknown): string {
  if (value && typeof value === 'object') {
    const message = (value as { message?: unknown }).message
    if (typeof message === 'string') return message
  }
  return textOf(value)
}

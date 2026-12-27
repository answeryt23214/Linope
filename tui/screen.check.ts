import assert from 'node:assert/strict'

import { cancellationTargets, initialUiState, reduceViewEvent } from './state.ts'
import { commandQueue, isInvocation } from './commands.ts'
import {
  applyScroll,
  displayWidth,
  followBottom,
  historyHit,
  historyLayout,
  renderScreen,
  retainScroll,
  scrollbarThumb,
  scrollToTrack,
  stripAnsi,
  wrapText,
  type Turn
} from './screen.ts'

const wide = displayWidth('一致性')
assert.equal(wide, 6)

const turns: Turn[] = [
  { role: 'user', text: '旧命令' },
  { role: 'assistant', text: `开始${'中'.repeat(400)}结束` }
]
const state = {
  clerk: 'here' as const,
  columns: 30,
  cwd: 'D:/other/Linope',
  processes: [{ activity: 'waiting' as const, capability: 'tools.bash', id: 'abc' }],
  rows: 16,
  status: 'ready' as const,
  turns
}

const bottom = renderScreen({ ...state, follow: true })
const top = renderScreen({ ...state, follow: false, scrollY: 0 })
const topLayout = historyLayout({ ...state, follow: false, scrollY: 0 })
const topLines = top.split('\n').slice(topLayout.historyTop, topLayout.historyTop + topLayout.historyRows)
const bottomLines = bottom.split('\n').slice(topLayout.historyTop, topLayout.historyTop + topLayout.historyRows)
assert.equal(bottom.includes('结束'), true)
assert.equal(bottom.includes('旧命令'), false)
assert.equal(top.includes('旧命令'), true)
assert.equal(top.includes('结束'), false)
assert.equal(bottom.includes('\x1b[3J'), false)
assert.equal(topLines.some(line => line.includes('█')), true)
assert.ok(topLines.every(line => displayWidth(line) === topLayout.width))
assert.equal(bottomLines.some(line => line.includes('█')), true)

const fitted = renderScreen({
  ...state,
  columns: 30,
  follow: true,
  rows: 24,
  turns: [{ role: 'user', text: 'hi' }]
})
const fittedLayout = historyLayout({ ...state, columns: 30, rows: 24 })
const fittedLines = fitted.split('\n').slice(fittedLayout.historyTop, fittedLayout.historyTop + fittedLayout.historyRows)
assert.equal(fitted.includes('hi'), true)
assert.equal(fittedLines.some(line => line.includes('█')), false)

const paused = renderScreen({ ...state, columns: 80, follow: false, focus: 'history', scrollY: 0 })
assert.equal(paused.split('\n').at(-2)?.includes('follow paused'), true)
assert.equal(paused.split('\n').at(-2)?.includes('history'), true)
assert.equal(historyHit(topLayout, topLayout.historyRow, 1), true)
assert.equal(historyHit(topLayout, topLayout.historyRow - 1, 1), false)
assert.equal(historyHit(topLayout, topLayout.historyRow, topLayout.scrollbarColumn + 1), false)

const pausedView = retainScroll({ scrollY: 4, follow: false }, 40, 10)
assert.deepEqual(pausedView, { scrollY: 4, follow: false })
assert.deepEqual(retainScroll({ scrollY: 4, follow: true }, 40, 10), followBottom(40, 10))
const lifted = applyScroll({ scrollY: 10, follow: true }, -1, 30, 10)
assert.equal(lifted.follow, false)
assert.equal(lifted.scrollY, 9)
assert.deepEqual(applyScroll(lifted, 100, 30, 10), { scrollY: 20, follow: true })
assert.deepEqual(scrollbarThumb(5, 10, 0, 10), null)
assert.ok(scrollbarThumb(30, 10, 0, 10))
assert.deepEqual(scrollToTrack(30, 10, 0), { scrollY: 0, follow: false })
assert.equal(scrollToTrack(30, 10, 99).follow, true)

let projected = initialUiState('D:/other/Linope')
projected = reduceViewEvent(projected, {
  data: { capability: 'tools.bash' },
  kind: 'process.started',
  pid: 50040,
  seq: 1,
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { activity: 'working' },
  kind: 'process.activity',
  pid: 50040,
  seq: 2,
  version: 1
})
assert.equal(projected.processes[0]?.id, '50040')
assert.equal(projected.processes[0]?.capability, 'tools.bash')
assert.equal(projected.processes[0]?.activity, 'busy')
projected = reduceViewEvent(projected, {
  data: {},
  kind: 'turn.started',
  seq: 3,
  turn_id: 'turn-1',
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { text: '你好' },
  kind: 'model.delta',
  seq: 4,
  turn_id: 'turn-1',
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { kind: 'agent.error', text: 'MCPHub is not running' },
  kind: 'agent.error',
  seq: 4,
  turn_id: 'turn-1',
  version: 1
})
assert.equal(projected.status, 'running')
assert.equal(projected.activeTurns.has('turn-1'), true)
projected = reduceViewEvent(projected, {
  data: { result: { type: 'model_turn', blocks: [{ type: 'text', text: '你好' }] } },
  kind: 'turn.completed',
  seq: 5,
  turn_id: 'turn-1',
  version: 1
})
assert.deepEqual(projected.turns, [
  { role: 'system', text: 'tools.bash started (pid 50040)' },
  { role: 'assistant', text: '你好' },
  { role: 'error', text: 'MCPHub is not running' }
])

projected = reduceViewEvent(projected, {
  data: { text: '甲' },
  kind: 'model.delta',
  pid: 20,
  seq: 6,
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { text: '乙' },
  kind: 'model.delta',
  pid: 21,
  seq: 7,
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { text: '一' },
  kind: 'model.delta',
  pid: 20,
  seq: 8,
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { result: '甲一' },
  kind: 'turn.completed',
  pid: 20,
  seq: 9,
  turn_id: 'turn-20',
  version: 1
})
const firstReply = projected.turns.find(turn => turn.source === '20')
const secondReply = projected.turns.find(turn => turn.source === '21')
assert.equal(firstReply?.text, '甲一')
assert.equal(firstReply?.stream, undefined)
assert.equal(secondReply?.text, '乙')
assert.equal(secondReply?.stream, true)

projected = reduceViewEvent(projected, {
  data: { text: 'A' },
  kind: 'model.delta',
  pid: 30,
  seq: 11,
  turn_id: '30',
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { text: 'B' },
  kind: 'model.delta',
  pid: 30,
  seq: 12,
  turn_id: '30.t1',
  version: 1
})
projected = reduceViewEvent(projected, {
  data: { text: '2' },
  kind: 'model.delta',
  pid: 30,
  seq: 13,
  turn_id: '30',
  version: 1
})
const samePid = projected.turns.filter(turn => turn.source === '30')
assert.deepEqual(samePid.map(turn => turn.text), ['A2', 'B'])
const beforeEmpty = projected.turns.length
projected = reduceViewEvent(projected, {
  data: { command: 'list', value: null },
  kind: 'command.completed',
  seq: 10,
  version: 1
})
assert.equal(projected.turns.length, beforeEmpty)
assert.equal(
  renderScreen({ ...state, columns: 80, runningTurns: 2, turns: projected.turns }).includes('running 2'),
  true
)
assert.equal(
  renderScreen({ ...state, columns: 80, turns: [{ role: 'assistant', source: '9748', text: '好' }] }).includes('[9748]'),
  true
)
assert.equal(renderScreen({ ...state, columns: 80 }).includes('clerk'), true)
assert.equal(renderScreen({ ...state, columns: 80 }).includes('tools.bash waiting'), true)

const longText = `${'alpha bravo charlie delta '.repeat(40)}\n${'中文折行'.repeat(80)}\n\n结尾`
const firstLines = wrapText(longText, 24)
const secondLines = wrapText(longText, 24)
assert.deepEqual(secondLines, firstLines)
assert.equal(firstLines.at(-1), '结尾')
assert.equal(firstLines.includes(''), true)
assert.equal(firstLines.some(line => line.startsWith('alpha bravo')), true)
assert.ok(firstLines.every(line => line === '' || displayWidth(line) <= 24))

const painted = renderScreen({
  ...state,
  columns: 40,
  rows: 48,
  turns: [{ role: 'assistant', text: longText }]
})
const paintedAgain = renderScreen({
  ...state,
  columns: 40,
  rows: 48,
  turns: [{ role: 'assistant', text: longText }]
})
assert.equal(paintedAgain, painted)
assert.equal(painted.includes('结尾'), true)

const live: Turn = { role: 'assistant', stream: true, text: 'ab' }
const early = renderScreen({ ...state, columns: 40, rows: 48, turns: [live] })
live.text = `${'中'.repeat(80)}结束`
const later = renderScreen({ ...state, columns: 40, rows: 48, turns: [live] })
assert.equal(later.includes('结束'), true)
assert.notEqual(later, early)

const historyOf = (text: string, role: Turn['role']) => {
  const view = { ...state, columns: 80, rows: 24, turns: [{ role, text }] }
  const screen = renderScreen(view)
  const layout = historyLayout(view)

  return screen.split('\n').slice(layout.historyTop, layout.historyTop + layout.historyRows).join('\n')
}

const firstHeading = historyOf('# 甲标题', 'assistant')
assert.equal(stripAnsi(firstHeading).includes('# 甲标题'), false)
assert.equal(stripAnsi(firstHeading).includes('甲标题'), true)
assert.equal(firstHeading.includes('\x1b[1m'), true)
assert.equal(firstHeading.includes('\x1b[4m'), true)

const secondHeading = historyOf('## 乙标题', 'assistant')
assert.equal(stripAnsi(secondHeading).includes('##'), false)
assert.equal(stripAnsi(secondHeading).includes('乙标题'), true)
assert.equal(secondHeading.includes('\x1b[1m'), true)
assert.equal(secondHeading.includes('\x1b[4m'), false)

const ruleView = { ...state, columns: 40, rows: 24, turns: [{ role: 'assistant' as const, text: '***' }] }
const ruleScreen = renderScreen(ruleView)
const ruleLayout = historyLayout(ruleView)
const ruleHistory = ruleScreen.split('\n').slice(ruleLayout.historyTop, ruleLayout.historyTop + ruleLayout.historyRows).join('\n')
assert.equal(stripAnsi(ruleHistory).includes('***'), false)
assert.equal(stripAnsi(ruleHistory).includes('─'.repeat(Math.min(ruleLayout.contentWidth - 2, 80))), true)

const emphasis = historyOf('**先花 5 分钟确认资格**：打开', 'assistant')
assert.equal(stripAnsi(emphasis).includes('**'), false)
assert.equal(stripAnsi(emphasis).includes('先花 5 分钟确认资格'), true)
assert.equal(emphasis.includes('\x1b[1m'), true)

const typed = historyOf('**保持** # 原样', 'user')
assert.equal(stripAnsi(typed).includes('**保持**'), true)
assert.equal(stripAnsi(typed).includes('# 原样'), true)

const receipt = '{"state":"continue","pointer":"answer","body":"你好！有什么我可以帮你的吗？"}'
const spoken = historyOf(receipt, 'assistant')
assert.equal(stripAnsi(spoken).includes('state'), false)
assert.equal(stripAnsi(spoken).includes('你好！有什么我可以帮你的吗？'), true)
const kept = historyOf(receipt, 'user')
assert.equal(stripAnsi(kept).includes('state'), true)
assert.equal(stripAnsi(kept).includes('pointer'), true)

const wrappedBold = wrapText(`\x1b[1m${'中'.repeat(10)}\x1b[22m`, 4)
assert.equal(stripAnsi(wrappedBold.join('')), '中'.repeat(10))
assert.ok(wrappedBold.every(line => displayWidth(line) <= 4))

const snapshot = {
  epoch: 'k1', workspace: 'workspace', seq: 10,
  processes: [{ pid: 20, instance_id: 'p1', ready: true, capability: 'context_scheduler' }],
  running: [
    { request_id: 'A', pid: 20, text: '相同问题', task_id: 't1', pc: 'wait_tool' },
    { request_id: 'B', pid: 20, text: '相同问题', state: 'waiting' },
    { request_id: 'stale', pid: 20, instance_id: 'p0' }
  ],
  history: { '20': { items: [{ kind: 'user', content: '之前' }, { kind: 'model', content: '已答' }] } }
}
let session = reduceViewEvent(initialUiState(''), { kind: 'kernel.snapshot', data: snapshot })
assert.deepEqual(session.turns.map(t => t.text), ['之前', '已答', '相同问题', '相同问题'])
assert.equal(session.running.get('A')?.task_id, 't1')
assert.deepEqual(cancellationTargets(session, ''), [])
assert.deepEqual(cancellationTargets(session, 'A'), ['A'])
assert.deepEqual(cancellationTargets(session, 'stale'), [])
assert.deepEqual(cancellationTargets(session, 'all'), ['A', 'B'])
const receive = (kind: string, request_id: string, data: Record<string, unknown>, seq: number) => {
  session = reduceViewEvent(session, { kind, request_id, data, seq })
}
receive('model.delta', 'A', { text: '过时' }, 10)
receive('turn.started', 'A', { text: '相同问题' }, 11)
receive('process.progress', 'B', { text: 'tool · dispatch-1' }, 12)
receive('capability.notice', 'A', { kind: 'agent.progress', text: '旧进度' }, 13)
receive('model.delta', 'B', { text: '乙' }, 14)
receive('model.reasoning.delta', 'A', { text: '思考' }, 15)
receive('model.delta', 'A', { text: '甲' }, 16)
for (let i = 0; i < 2; i++) {
  session = reduceViewEvent(session, { kind: 'kernel.snapshot', data: { ...snapshot, seq: 16 } })
}
assert.deepEqual(session.turns.map(t => t.requestId), [undefined, undefined, 'A', 'A', 'A', 'B', 'B', 'B'])
assert.equal(session.turns[3].text, '旧进度')
assert.equal(session.turns[4].reasoning, '思考')
assert.equal(session.turns[4].text, '甲')
assert.match(session.turns[6].text, /tool.*dispatch-1/)
assert.equal(session.turns[7].text, '乙')
assert.ok(session.turns.every(t => t.source === '20'))
receive('command.failed', 'B', { error: 'Cancelled' }, 17)
receive('action.failed', 'B', { error: 'Cancelled' }, 18)
receive('model.delta', 'B', { text: '迟到' }, 19)
assert.equal(session.status, 'running')
assert.deepEqual(cancellationTargets(session, ''), ['A'])
assert.deepEqual(session.turns.filter(t => t.stream).map(t => t.requestId), ['A'])
receive('command.completed', 'A', { result: '答甲' }, 20)
receive('turn.completed', 'A', { result: '答甲' }, 21)
assert.equal(session.status, 'ready')
assert.equal(session.turns.filter(t => t.text === '答甲').length, 1)
assert.equal(session.turns.filter(t => t.role === 'error').length, 1)
assert.equal(session.turns.at(-1)?.requestId, 'B')
session = reduceViewEvent(session, {
  kind: 'kernel.snapshot', data: { ...snapshot, seq: 22, running: [{ request_id: 'M', text: '独立' }] }
})
assert.deepEqual(session.turns.map(t => t.text), ['之前', '已答', '独立'])
assert.deepEqual(cancellationTargets(session, ''), ['M'])
session = reduceViewEvent(session, {
  kind: 'kernel.snapshot', data: { ...snapshot, seq: 0, epoch: 'k2', running: [], history: {} }
})
assert.deepEqual(session.turns, [])
assert.deepEqual(cancellationTargets(session, 'all'), [])

assert.equal(isInvocation('load env test.env'), false)
assert.equal(isInvocation('load tool 20 with model -- hello'), true)
const dispatch = commandQueue()
const order: string[] = []
let release!: () => void
const barrier = new Promise<void>(resolve => { release = resolve })
const management = dispatch('process start demo', async () => { order.push('start'); await barrier })
const queued = dispatch('model use demo', async () => order.push('model'))
await dispatch('ask 20 -- hi', async () => order.push('ask'))
assert.deepEqual(order, ['ask', 'start'])
release()
await Promise.all([management, queued])
assert.deepEqual(order, ['ask', 'start', 'model'])

console.log('tui screen checks passed')

for (const capability of ['context_scheduler', 'context_scheduler.linope_scheduler']) {
  const open = reduceViewEvent(initialUiState(), { kind: 'process.started', pid: 88, data: { capability } })
  const query = reduceViewEvent(open, { kind: 'command.completed', pid: 88, request_id: 'query',
    data: { result: [{ role: 'user', content: 'history' }] } })
  const stream = reduceViewEvent(query, { kind: 'model.delta', pid: 88, request_id: 'auto', data: { text: '中间内容' } })
  const done = reduceViewEvent(stream, { kind: 'command.completed', pid: 88, request_id: 'auto',
    data: { result: { type: 'model_turn', blocks: [{ type: 'text', text: '最终回答' }] } } })
  assert.deepEqual(done.turns.filter(t => t.role === 'assistant').map(t => t.text), ['最终回答'])
  assert.equal(query.turns.at(-1)?.role, 'system')
  assert.match(query.turns.at(-1)!.text, /上下文查询结果[\s\S]+history/)
}

{
  const source = await import('node:fs').then((fs) => fs.readFileSync(new URL('./main.ts', import.meta.url), 'utf8'))
  assert.match(source, /log runtime/)
  assert.match(source, /context.search/)
}

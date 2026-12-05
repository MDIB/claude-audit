import { expect, test } from 'claude-code/testing'

const ROWS = [
  {
    id: 'toolu_2',
    toolUseId: 'toolu_2',
    at: '2026-12-05T13:15:01Z',
    dir: '/home/me/proj',
    log: 'proj',
    description: 'Read the audit hook',
    command: 'cat hooks/audit-bash.sh',
    pretty: 'cat hooks/audit-bash.sh',
    asLogged: false,
    agent: null,
    background: false,
    why: 'I will start by finding how the audit works.',
    earlier: '',
    audited: true,
    inTranscript: true,
    status: 'ok',
    output: '#!/bin/bash',
    outputLines: 1,
  },
  {
    id: 'toolu_1',
    toolUseId: 'toolu_1',
    at: '2026-12-05T13:14:59Z',
    dir: '/home/me/proj',
    log: null,
    description: 'Probe the endpoint',
    command: 'curl -s http://example.invalid',
    pretty: 'curl -s http://example.invalid',
    asLogged: false,
    agent: 'a1',
    background: false,
    why: '',
    earlier: '',
    audited: false,
    inTranscript: true,
    status: 'error',
    output: 'Exit code 6',
    outputLines: 1,
  },
]
const HELPER = JSON.stringify({
  sid: 'sess-1',
  rows: ROWS,
  stats: { total: 2, audited: 1, unaudited: 1, errors: 1, agents: 1 },
  agents: { a1: { id: 'a1', type: 'general-purpose', description: 'probe' } },
})

const PANE = {
  plugin: 'session-audit',
  component: 'Pane',
  requestId: 'session-audit',
  props: {
    title: 'Audit',
    isFocused: true,
    bodyColumns: 70,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 40 },
    view: {},
  },
} as const

function engine(on: any, forked: string[], fork = true) {
  on('command.register', () => ({ value: { command: 'audit' } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'sess-1' }))
  on('session.info', () => ({ value: { transcriptPath: '/t/sess-1.jsonl' } }))
  on('process.run', () => ({
    value: { exitCode: 0, stdout: HELPER, stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
  }))
  on('store.get', () => ({ value: undefined }))
  on('store.set', () => ({ value: undefined }))
  on('store.delete', () => ({ value: undefined }))
  on('session.model', () => ({ value: 'claude-test' }))
  on('ui.panes', () => ({ value: [] }))
  if (fork)
    on('model.fork', (_: any, e: any) => {
      forked.push(e.prompt)
      return { value: { isAnswered: true, text: 'To learn how **auditing** is wired.', usage: {} } }
    })
}

for (const surface of ['terminal', 'desktop'] as const) {
  test(`lists commands, opens one and threads a why, on ${surface}`, async ($, on) => {
    const forked: string[] = []
    engine(on, forked)
    await $.session.start({ cwd: '/', surface, isInteractive: true })
    await $.command.run({ command: 'audit', args: '' } as any)

    const ui = await $.ui.mount({ ...PANE, surface })
    expect((await ui.find({ type: 'Text', text: /Read the audit hook/ }))?.text).toContain('Read the audit hook')
    expect((await ui.find({ type: 'Text', text: /NOT AUDITED/ }))?.text).toContain('NOT AUDITED')

    await ui.press({ key: 'toolu_2' })
    expect(await ui.find({ key: 'why-toolu_2' })).toBeTruthy()
    expect((await ui.find({ type: 'Text', text: /finding how the audit works/ })) ?? (await ui.find({ type: 'Markdown' }))).toBeTruthy()

    await ui.press({ key: 'why-toolu_2' })
    expect(forked.length).toBe(1)
    expect(forked[0]).toContain('cat hooks/audit-bash.sh')
    expect(forked[0]).toContain('I will start by finding how the audit works.')
    expect(await ui.find({ key: 'follow-toolu_2' })).toBeTruthy()

    await ui.input({ key: 'follow-toolu_2', text: 'Was it necessary?' })
    expect(forked.length).toBe(2)
    expect(forked[1]).toContain('Q: Why did you run this command')
    expect(forked[1]).toContain('Question: Was it necessary?')

    // Filter to failures: only the curl row remains.
    await ui.press({ key: 'f-errors' })
    expect(await ui.find({ key: 'toolu_2' })).toBeFalsy()
    expect(await ui.find({ key: 'toolu_1' })).toBeTruthy()
    await ui.unmount()
  })
}

test('a fresh resume with nothing to fork answers from the record', async ($, on) => {
  const forked: string[] = []
  engine(on, forked, false)
  on('model.fork', () => ({ value: { isAnswered: false, reason: 'nothing-to-fork', usage: {} } as any }))
  on('model.complete', () => ({ value: { isAnswered: true, text: 'From the record: a probe.', usage: {} } as any }))
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'audit', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'toolu_1' })
  await ui.press({ key: 'why-toolu_1' })
  expect((await ui.find({ type: 'Text', text: /record only/ }))?.text).toContain('record only')
  await ui.unmount()
})

test('a request that throws ends as a failed turn, never stuck pending', async ($, on) => {
  engine(on, [], false)
  on('model.fork', () => {
    throw new Error('network down')
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'audit', args: '' } as any)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'toolu_2' })
  await ui.press({ key: 'why-toolu_2' })
  expect((await ui.find({ type: 'Text', text: /no answer/ }))?.text).toContain('no answer')
  expect(await ui.find({ type: 'Text', text: /Thinking it over/ })).toBeFalsy()
  // the Why button is back, so the person can ask again
  expect(await ui.find({ key: 'why-toolu_2' })).toBeTruthy()
  await ui.unmount()
})

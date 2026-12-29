import { expect, test } from 'claude-code/testing'

const PANE = {
  plugin: 'llm-wiki', component: 'Pane', requestId: 'wiki-settings',
  props: { title: 'LLM Wiki の設定', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const
const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const
const NOW = {
  ready: true,
  write: 'auto', submit: 'manual', everywhere: false, mark: 'm1', told: [] as string[],
  wikis: ['https://github.com/example/notes', 'https://github.com/example/second'],
  names: { 'https://github.com/example/notes': 'example/notes', 'https://github.com/example/second': 'example/second' },
  folders: [{ path: '/work/tool', wiki: '', write: '', off: null, used: true }],
  choices: {
    write: [['auto', '自動', '聞かずに書く'], ['propose', '提案', '聞いてから書く']],
    everywhere: [['off', 'プロジェクトだけ', ''], ['on', 'PC 全体', '']],
    submit: [['auto', '書き終わるたび', ''], ['manual', '頼んだとき', '']],
  },
}

/** コマンドの代わり。動かされた引数と、渡された変更を残す。 */
function python(on: Parameters<Parameters<typeof test>[1]>[1], told: string[] = [], opened = 'ブラウザで開いた: http://127.0.0.1:20000/notes/', answers: Record<string, unknown> = {}) {
  const ran: { argv: readonly string[]; set: unknown }[] = []
  let now = { ...NOW }
  on('session.cwd', () => ({ value: '/work/here' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', (_, e) => {
    if (e.argv.includes('browse')) {
      ran.push({ argv: e.argv, set: null })
      return { value: { exitCode: 0, stdout: opened, stderr: '' } }
    }
    const set = e.init?.stdin ? JSON.parse(e.init.stdin) : null
    ran.push({ argv: e.argv, set })
    const answer = answers[set?.do ?? (e.argv.includes('--file') ? '' : 'look')]
    if (answer) return { value: { exitCode: 0, stdout: typeof answer === 'string' ? answer : JSON.stringify(answer), stderr: '' } }
    if (set?.write && e.argv.includes('--yes')) now = { ...now, write: set.write }
    return { value: { exitCode: 0, stdout: JSON.stringify({ ...now, told: set?.submit ? told : [] }), stderr: '' } }
  })
  return ran
}

test('開くと今の設定が出て、選ぶとその場で書く', async ($, on) => {
  const ran = python(on)
  for (const surface of SURFACES) {
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: /\/work\/tool/ })).toBeDefined()
    if (surface === 'mobile') await ui.press({ key: 'write propose' })
    else await ui.select({ key: 'write', value: 'propose' })
    expect(ran.at(-1)?.set).toEqual({ write: 'propose' })
    expect(ran.at(-1)?.argv.includes('--yes')).toBe(true)
    expect(ran.at(-1)?.argv.includes('m1')).toBe(true)
    await ui.unmount()
  }
})

test('読む画面を、ブラウザで開く', async ($, on) => {
  const ran = python(on)
  for (const surface of SURFACES) {
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    await ui.press({ key: 'browse' })
    expect(ran.at(-1)?.argv.slice(-2)).toEqual(['browse', '--clicked'])
    expect(await ui.find({ type: 'Text', text: /ブラウザで開いた/ })).toBeDefined()
    await ui.unmount()
  }
})

test('開けなかったら、理由だけを出す', async ($, on) => {
  python(on, [], 'state: git_error\n\n開けない理由')
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'browse' })
  expect(await ui.find({ type: 'Text', text: /^開けない理由$/ })).toBeDefined()
  await ui.unmount()
})

test('ためた分が公開されるときは、先に確かめる', async ($, on) => {
  const ran = python(on, ['ためてある 2 件を、次の書き込みと一緒に公開する'])
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.select({ key: 'submit', value: 'auto' })
  expect(ran.at(-1)?.argv.includes('--yes')).toBe(false)
  expect(await ui.find({ type: 'Text', text: /2 件/ })).toBeDefined()
  await ui.press({ key: 'yes' })
  expect(ran.at(-1)?.argv.includes('--yes')).toBe(true)
  expect(ran.at(-1)?.set).toEqual({ submit: 'auto' })
  await ui.unmount()
})

const URL = 'https://github.com/example/notes'
const STATE = { wiki: URL, started: true, scopes: ['common', 'tool'], words: '', mark: '', accepted: true, waiting: false, problem: '' }
const HERE = { folder: '/work/here', exists: false, problem: '', notes: [], changed: [], foreign: false, wiki: '', scope: '', write: '' }

test('まだ設定していなければ、URL を聞いて、つなぐ', async ($, on) => {
  const answers: Record<string, unknown> = { look: { ready: false, problem: '', choices: NOW.choices }, register: 'つながらない', wiki: { ...STATE, started: false }, project: HERE, init: STATE }
  const ran = python(on, [], '', answers)
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.input({ key: 'url', text: URL })
  expect(ran.at(-1)?.set).toEqual({ do: 'register', wiki: URL, user: '' })
  expect(ran.at(-1)?.argv.includes('--yes')).toBe(true)
  expect(await ui.find({ type: 'Text', text: /^つながらない$/ })).toBeDefined()
  answers.register = { ...NOW, wikis: [URL], wiki: URL }
  await ui.press({ key: 'register' })
  expect(await ui.find({ type: 'Text', text: /使えるようになりました/ })).toBeDefined()
  await ui.press({ key: `init ${URL}` })
  expect(ran.at(-1)?.set).toEqual({ do: 'init', wiki: URL })
  expect(await ui.find({ type: 'Text', text: /scope: common、tool/ })).toBeDefined()
  await ui.unmount()
})

test('決まりは、全文を見せてから認める', async ($, on) => {
  const waiting = { ...STATE, words: '先に tool を見る', mark: 'w1', accepted: false }
  const ran = python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: waiting, project: HERE, accept: { ...waiting, accepted: true } })
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'check' })
  expect(await ui.find({ type: 'Text', text: /先に tool を見る/ })).toBeDefined()
  await ui.press({ key: `accept ${URL}` })
  expect(ran.at(-1)?.set).toEqual({ do: 'accept', wiki: URL, mark: 'w1' })
  expect(await ui.find({ key: `accept ${URL}` })).toBeUndefined()
  await ui.unmount()
})

test('1 つの wiki を読めなくても、ほかは出す。登録していない wiki のプロジェクトは、選ぶまで書かせない', async ($, on) => {
  const answers: Record<string, unknown> = { project: { ...HERE, exists: true, foreign: true, wiki: 'https://example.com/team/wiki.git', scope: 'x' }, wiki: 'state: git_error\n\n取り込めない' }
  python(on, [], '', answers)
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'check' })
  expect(await ui.find({ type: 'Text', text: /取り込めない/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /登録していません/ })).toBeDefined()
  expect(await ui.find({ key: 'preview' })).toBeUndefined()
  await ui.unmount()
})

test('プロジェクトの設定は、書くファイルを見せてから書く', async ($, on) => {
  const ran = python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: { ...HERE, wiki: URL, scope: 'tool', changed: ['.llm-wiki.json: 新しく作る'] } })
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'check' })
  await ui.select({ key: 'project scope', value: 'tool' })
  await ui.press({ key: 'preview' })
  expect(ran.at(-1)?.set).toEqual({ do: 'project', folder: '/work/here', wiki: URL, scope: 'tool', write: '' })
  expect(ran.at(-1)?.argv.includes('--yes')).toBe(false)
  expect(await ui.find({ type: 'Text', text: /新しく作る/ })).toBeDefined()
  await ui.press({ key: 'write files' })
  expect(ran.at(-1)?.argv.includes('--yes')).toBe(true)
  await ui.unmount()
})

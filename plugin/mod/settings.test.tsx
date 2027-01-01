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
    mine: [['', '決めない', 'プロジェクトに任せる']],
    write: [['auto', '自動', '聞かずに書く'], ['propose', '提案', '聞いてから書く']],
    everywhere: [['off', 'プロジェクトだけ', ''], ['on', 'PC 全体', '']],
    submit: [['auto', '書き終わるたび', ''], ['manual', '頼んだとき', '']],
    confirm_by: [['other', '別の人', '別の人が確かめる'], ['self', '別の作業', '本人でもよい']],
  },
}

/** コマンドの代わり。動かされた引数と、渡された変更を残す。answers の関数は、動いている間に呼ぶ。 */
function python(on: Parameters<Parameters<typeof test>[1]>[1], told: string[] = [], opened = 'ブラウザで開いた: http://127.0.0.1:20000/notes/', answers: Record<string, unknown> = {}) {
  const ran: { argv: readonly string[]; set: unknown }[] = []
  let now = { ...NOW }
  on('session.cwd', () => ({ value: '/work/here' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('process.run', async (_, e) => {
    if (e.argv.includes('browse')) {
      ran.push({ argv: e.argv, set: null })
      return { value: { exitCode: 0, stdout: opened, stderr: '' } }
    }
    const set = e.init?.stdin ? JSON.parse(e.init.stdin) : null
    ran.push({ argv: e.argv, set })
    const given = answers[set?.do ?? (e.argv.includes('--file') ? '' : 'look')]
    const answer = typeof given === 'function' ? await given() : given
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
const STATE = { wiki: URL, started: true, scopes: ['common', 'tool'], rules: { confirm_by: 'other', min_verifications: 1, policies: {}, marks: { 'wiki.config.json': 'c1' }, problems: [] }, waiting: false, problem: '', rewritten: null, public: '' }
const HERE = { folder: '/work/here', exists: false, problem: '', notes: [], changed: [], exposed: '', foreign: false, wiki: '', scope: '', write: '' }

test('まだ設定していなければ、URL を聞いて、つなぐ', async ($, on) => {
  const answers: Record<string, unknown> = { look: { ready: false, problem: '', choices: NOW.choices }, register: 'つながらない', wiki: { ...STATE, started: false, rules: null }, project: HERE, init: STATE }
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
  await ui.select({ key: `init by ${URL}`, value: 'self' })
  await ui.press({ key: `init ${URL}` })
  expect(ran.at(-1)?.set).toEqual({ do: 'init', wiki: URL, confirm_by: 'self' })
  expect(await ui.find({ type: 'Text', text: /scope: common、tool$/ })).toBeDefined()
  await ui.unmount()
})

test('全員に効く設定は、管理者のタブにだけ出る', async ($, on) => {
  const ran = python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: HERE })
  for (const surface of SURFACES) {
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    const rules = async () => [await ui.find({ key: surface === 'mobile' ? `confirm ${URL} self` : `confirm ${URL}` }), await ui.find({ type: 'Text', text: /この wiki を使う全員|その wiki を使う全員/ })].map(Boolean)
    const mine = async () => Boolean(await ui.find({ key: surface === 'mobile' ? 'write propose' : 'write' }))
    await ui.press({ key: 'check' })
    expect([await rules(), await mine()]).toEqual([[false, false], true])
    expect(await ui.find({ type: 'Text', text: /確定の条件: .+1 人/ })).toBeDefined()
    const before = ran.length
    await ui.press({ key: 'tab admin' })
    expect([await rules(), await mine()]).toEqual([[true, true], false])
    expect(ran.length).toBe(before)  // もう読んであれば、読み直さない
    await ui.press({ key: 'tab mine' })
    expect([await rules(), await mine()]).toEqual([[false, false], true])
    await ui.unmount()
  }
})

test('まだ公開できていない知らせは、どちらのタブにも出る。履歴が書き直されている間は、管理者のタブへ案内しない', async ($, on) => {
  const answers: Record<string, unknown> = { look: { ...NOW, wikis: [URL] }, wiki: { ...STATE, waiting: true }, project: HERE }
  python(on, [], '', answers)
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'check' })
  const seen = async (text: RegExp) => Boolean(await ui.find({ type: 'Text', text }))
  expect([await seen(/まだ公開できていません/), await seen(/変えるのは「管理者」/)]).toEqual([true, true])
  await ui.press({ key: 'tab admin' })
  expect(await seen(/まだ公開できていません/)).toBe(true)
  await ui.press({ key: 'tab mine' })
  answers.wiki = { ...STATE, rewritten: { mark: 'n1', empty: false, lost: 3, gone: [], gone_count: 0, changed: [], changed_count: 0, waiting: 0 } }
  await ui.press({ key: 'check' })
  expect([await seen(/確定の条件: /), await seen(/変えるのは「管理者」/)]).toEqual([true, false])
  await ui.unmount()
})

test('確定の条件は、選んだだけでは書かず、ボタンで書く', async ($, on) => {
  const after = { ...STATE, rules: { ...STATE.rules, confirm_by: 'self', marks: { 'wiki.config.json': 'c2' } } }
  const ran = python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: HERE, confirm: after })
  for (const surface of SURFACES) {
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    await ui.press({ key: 'tab admin' })
    expect(await ui.find({ key: `save confirm ${URL}` })).toBeUndefined()
    if (surface === 'mobile') await ui.press({ key: `confirm ${URL} self` })
    else await ui.select({ key: `confirm ${URL}`, value: 'self' })
    expect(ran.at(-1)?.set).toEqual({ do: 'project', folder: '/work/here' })
    await ui.press({ key: `save confirm ${URL}` })
    expect(ran.at(-1)?.set).toEqual({ do: 'confirm', wiki: URL, confirm_by: 'self', min_verifications: 1, mark: 'c1' })
    expect(await ui.find({ key: `save confirm ${URL}` })).toBeUndefined()
    await ui.unmount()
  }
})

test('方針は、畳んだ中で書く。無ければ、何も言わない', async ($, on) => {
  const answers: Record<string, unknown> = { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: HERE, policy: 'state: conflict\n\nほかの人が変えた' }
  const ran = python(on, [], '', answers)
  for (const surface of SURFACES.filter(one => one !== 'mobile')) {
    answers.wiki = STATE
    answers.policy = 'state: conflict\n\nほかの人が変えた'
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    await ui.press({ key: 'tab admin' })
    expect(await ui.find({ type: 'Text', text: /書くことと書かないこと|方針/ })).toBeUndefined()
    const key = `policy text ${URL} common`
    expect(await ui.find({ key })).toBeUndefined()
    await ui.press({ key: `policy ${URL}` })
    // 書いている間に、ほかの人が変えていたら、今の中身を見せてから、入れ替えてもらう
    answers.wiki = { ...STATE, rules: { ...STATE.rules, policies: { common: '# 方針\n\n- 先の人の文章' }, marks: { 'rules/common.md': 'p2' } } }
    await ui.input({ key, text: '- 書かない: 見積もり' })
    expect(ran.filter(one => (one.set as { do?: string } | null)?.do === 'policy').at(-1)?.set).toEqual({ do: 'policy', wiki: URL, name: 'common', text: '- 書かない: 見積もり', mark: '' })
    expect(await ui.find({ type: 'Text', text: /ほかの人が変えました.*先の人の文章/s })).toBeDefined()
    answers.policy = { ...STATE, rules: { ...STATE.rules, policies: { common: '- 書かない: 見積もり' }, marks: { 'rules/common.md': 'p3' } } }
    await ui.press({ key: `save policy ${URL}` })
    expect(ran.at(-1)?.set).toEqual({ do: 'policy', wiki: URL, name: 'common', text: '- 書かない: 見積もり', mark: 'p2' })
    expect(await ui.find({ type: 'Text', text: /書くことと書かないこと\(common\): 書かない: 見積もり/ })).toBeDefined()
    await ui.press({ key: `policy ${URL}` })
    await ui.unmount()
  }
})

test('携帯のアプリでは、打つ欄が出ないので、方針はブラウザで決めてもらう', async ($, on) => {
  const written = { ...STATE, rules: { ...STATE.rules, policies: { common: '- 書かない: 見積もり' } } }
  python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: written, project: HERE })
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'mobile' })
  await ui.press({ key: 'tab admin' })
  expect(await ui.find({ key: `policy ${URL}` })).toBeUndefined()
  expect(await ui.find({ key: `save policy ${URL}` })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /ブラウザの設定で決めます/ })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /書かない: 見積もり/ })).toBeDefined()
  await ui.unmount()
})

test('方針を書いている間に、ほかの scope の方針が増えても、書いている欄は替わらない', async ($, on) => {
  const answers: Record<string, unknown> = { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: HERE, policy: 'state: git_error\n\n出せない' }
  const ran = python(on, [], '', answers)
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab admin' })
  await ui.press({ key: `policy ${URL}` })
  answers.wiki = { ...STATE, rules: { ...STATE.rules, policies: { tool: '- 道具の方針' }, marks: { 'rules/tool.md': 't1' } } }
  await ui.input({ key: `policy text ${URL} common`, text: '- 共通の下書き' })
  expect(await ui.find({ key: `policy text ${URL} tool` })).toBeUndefined()
  await ui.press({ key: `save policy ${URL}` })
  expect(ran.filter(one => (one.set as { do?: string } | null)?.do === 'policy').at(-1)?.set).toEqual({ do: 'policy', wiki: URL, name: 'common', text: '- 共通の下書き', mark: '' })
  await ui.unmount()
})

test('方針を保存している間に打った続きは、残る', async ($, on) => {
  const key = `policy text ${URL} common`
  const saved = (text: string, mark: string) => ({ ...STATE, rules: { ...STATE.rules, policies: { common: text }, marks: { 'rules/common.md': mark } } })
  const answers: Record<string, unknown> = { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: HERE }
  const ran = python(on, [], '', answers)
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'tab admin' })
  await ui.press({ key: `policy ${URL}` })
  answers.policy = async () => {
    await new Promise(done => setTimeout(done, 100))
    return saved('- 前半', 'p1')
  }
  await ui.input({ key, text: '- 前半', kind: 'change' })
  const saving = ui.press({ key: `save policy ${URL}` })
  await new Promise(done => setTimeout(done, 30))
  await Promise.all([saving, ui.input({ key, text: '- 前半と続き', kind: 'change' })])
  expect(await ui.find({ type: 'Text', text: /ほかの人が変えました/ })).toBeUndefined()
  answers.policy = saved('- 前半と続き', 'p2')
  await ui.press({ key: `save policy ${URL}` })
  expect(ran.at(-1)?.set).toEqual({ do: 'policy', wiki: URL, name: 'common', text: '- 前半と続き', mark: 'p1' })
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

test('PC 全体で使う人には、フォルダとプロジェクトの設定を畳んでおく', async ($, on) => {
  const ran = python(on, [], '', { look: { ...NOW, wikis: [URL], folders: [], everywhere: true }, wiki: STATE, project: HERE })
  for (const surface of SURFACES) {
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    const seen = async () => [await ui.find({ key: 'preview' }), await ui.find({ key: 'here' })].map(Boolean)
    expect(await seen()).toEqual([false, false])
    await ui.press({ key: 'fold folders' })
    expect(await seen()).toEqual([false, true])
    await ui.press({ key: 'fold project' })
    expect(ran.at(-1)?.set).toEqual({ do: 'project', folder: '/work/here' })  // まだ読んでいなければ、開いたときに読む
    expect(await seen()).toEqual([true, true])
    await ui.press({ key: 'fold project' })
    expect(await seen()).toEqual([false, true])
    await ui.unmount()
  }
})

test('プロジェクトにできないフォルダでは、確かめた後に、そう伝える', async ($, on) => {
  python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: STATE, project: 'state: errors\n\nプロジェクトにできない' })
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  const seen = async (text: RegExp) => Boolean(await ui.find({ type: 'Text', text }))
  expect([await seen(/を押すと出ます/), await seen(/プロジェクトとして使えないか/)]).toEqual([true, false])
  await ui.press({ key: 'check' })
  expect([await seen(/を押すと出ます/), await seen(/プロジェクトとして使えないか/)]).toEqual([false, true])
  await ui.unmount()
})

test('書き方を、プロジェクトに任せられる', async ($, on) => {
  const ran = python(on)
  for (const surface of SURFACES) {
    await $.command.run({ command: 'wiki-settings', args: '' })
    const ui = await $.ui.mount({ ...PANE, surface })
    if (surface === 'mobile') await ui.press({ key: 'write -' })
    else await ui.select({ key: 'write', value: '-' })
    expect(ran.at(-1)?.set).toEqual({ write: '' })
    await ui.unmount()
  }
})

/** session_guide.py の代わり。渡す文が空なら、何も出さない。only があれば、その名前の Python だけがある。 */
function guided(on: Parameters<Parameters<typeof test>[1]>[1], text: string, only = '') {
  const ran: { argv: readonly string[]; stdin: unknown }[] = []
  on('prompt.context', (_, e) => ({ blocks: e.blocks, instructionFiles: e.instructionFiles }))  // Claude Code の代わり。受け取ったまま返す
  on('session.cwd', () => ({ value: '/work/here' }))
  on('process.run', (_, e) => {
    ran.push({ argv: e.argv, stdin: e.init?.stdin })
    if (only && e.argv[0] !== only) throw new Error('ENOENT')
    return { value: { exitCode: 0, stdout: text && JSON.stringify({ additionalContext: text }), stderr: '' } }
  })
  return ran
}
const FILE = { path: '/work/here/CLAUDE.md', kind: 'project', content: '前からある指示' } as const

test('会話の初めに、AI への案内を、指示のファイルと並べて渡す', async ($, on) => {
  const ran = guided(on, '# LLM Wiki', 'python3')
  const { instructionFiles } = await $.prompt.context({ blocks: [], instructionFiles: [FILE] })
  expect(instructionFiles?.map(file => file.content)).toEqual(['前からある指示', '# LLM Wiki'])
  expect(ran.map(one => one.argv[0])).toEqual(['python', 'python3'])
  expect(ran.at(-1)?.argv.slice(1).join(' ')).toMatch(/scripts\/session_guide\.py claude$/)
  expect(JSON.parse(String(ran.at(-1)?.stdin))).toEqual({ cwd: '/work/here' })
})

test('渡す案内が無ければ、何も足さず、ほかの Python も試さない', async ($, on) => {
  const ran = guided(on, '')
  expect((await $.prompt.context({ blocks: [], instructionFiles: [FILE] })).instructionFiles?.length ?? 1).toBe(1)
  expect(ran.length).toBe(1)
})

test('Python が無くても、会話は始まる', async ($, on) => {
  guided(on, '# LLM Wiki', 'どれも無い')
  expect((await $.prompt.context({ blocks: [{ name: 'x', text: 'y' }], instructionFiles: [FILE] })).blocks.map(block => block.name)).toEqual(['x'])
})

test('ほかの mod が指示の文を書き換えていたら、別の欄で渡す', async ($, on) => {
  guided(on, '# LLM Wiki')
  expect((await $.prompt.context({ blocks: [{ name: 'claudeMd', text: '書き換えた文' }] })).blocks.map(block => block.name)).toEqual(['claudeMd', 'llmWiki'])
})

test('履歴が書き直されていたら、ブラウザで開いた画面へ案内するだけ', async ($, on) => {
  const rewritten = { mark: 'n1', empty: false, lost: 3, gone: ['common/a'], gone_count: 1, changed: [], changed_count: 0, waiting: 0 }
  const ran = python(on, [], '', { look: { ...NOW, wikis: [URL] }, wiki: { ...STATE, rewritten }, project: HERE })
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'check' })
  expect(await ui.find({ type: 'Text', text: /履歴が、書き直されています/ })).toBeDefined()
  expect(await ui.find({ key: `confirm ${URL}` })).toBeUndefined()
  await ui.press({ key: `history ${URL}` })
  expect(ran.at(-1)?.argv.slice(-1)).toEqual(['settings'])
  expect(ran.some(one => (one.set as { do?: string } | null)?.do === 'history')).toBe(false)
  await ui.unmount()
})

test('だれにでも読めるときの注意を出す', async ($, on) => {
  const answers: Record<string, unknown> = { look: { ...NOW, wikis: [URL] }, wiki: { ...STATE, public: 'ログインしなくても読めます。' }, project: { ...HERE, exists: true, wiki: URL } }
  python(on, [], '', answers)
  await $.command.run({ command: 'wiki-settings', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await ui.press({ key: 'check' })
  expect(await ui.find({ type: 'Text', text: /^ログインしなくても読めます。$/ })).toBeDefined()
  answers.project = { ...HERE, wiki: URL, changed: ['.llm-wiki.json: 新しく作る'], exposed: 'このプロジェクトは、だれでも読めます。' }
  await ui.select({ key: 'project scope', value: 'tool' })
  await ui.press({ key: 'preview' })
  expect(await ui.find({ type: 'Text', text: /このプロジェクトは、だれでも読めます。/ })).toBeDefined()
  await ui.unmount()
})

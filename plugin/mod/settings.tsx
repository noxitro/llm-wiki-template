// Claude Code の pane に、設定の画面を出す。中身は、ブラウザの画面(plugin/browse/settings.html)と同じコマンドで読み書きする。
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { WikiChange, FolderRule, WikiSettings } from '../types'

const NAME = 'wiki-settings'
const TITLE = 'LLM Wiki の設定'
const shown = atom({ plugin: 'llm-wiki', key: 'settings' } as const, null, { shape: 'settings-1' })
const said = atom({ plugin: 'llm-wiki', key: 'said' } as const, '', { shape: 'said-1' })
const asking = atom({ plugin: 'llm-wiki', key: 'asking' } as const, null, { shape: 'asking-1' })

/** wiki_admin.py を動かす。Python の名前は PC によって違う。 */
async function admin($: EngineInterface, args: string[], stdin = ''): Promise<string> {
  let last = 'Python 3.10 以上が見つかりません'
  for (const python of ['python', 'python3']) {
    try {
      const { stdout, stderr } = await $.process.run([python, `${$.plugin.root}/scripts/${args[0]}`, ...args.slice(1)], { stdin, timeoutMs: 120_000, env: { PYTHONUTF8: '1' } })
      if (stdout.trim()) return stdout.trim()
      last = stderr.trim().split('\n').pop() || last
    } catch {
      // この名前の Python が無い。次を試す
    }
  }
  throw new Error(last)
}

async function call($: EngineInterface, args: string[], stdin?: string): Promise<WikiSettings> {
  const out = await admin($, ['wiki_admin.py', 'settings', '--json', ...args], stdin)
  if (!out.startsWith('{')) throw new Error(out.replace(/^state: \S+\s*/, ''))
  return JSON.parse(out) as WikiSettings
}

const load = async ($: EngineInterface): Promise<void> => {
  try {
    const now = await call($, [])
    await update($, shown, () => now)
    await update($, said, () => '')
  } catch (error) {
    await update($, shown, () => null)
    await update($, said, () => String((error as Error).message))
  }
}

/** 選んだら、その場で書く。ためてあった書き込みが公開されるときだけ、先に確かめる。 */
async function change($: EngineInterface, set: WikiChange, sure = false): Promise<void> {
  const now = await read($, shown)
  if (!now) return
  const send = (yes: boolean) => call($, ['--file', '-', '--mark', now.mark, ...(yes ? ['--yes'] : [])], JSON.stringify(set))
  try {
    if (set.submit && !sure) {
      const { told } = await send(false)
      if (told?.length) {
        await update($, asking, () => ({ set, told }))
        return
      }
    }
    const after = await send(true)
    await update($, shown, () => after)
    await update($, said, () => ['保存しました。次に始めるセッションから効きます。', ...(after.kept ?? []).map(line => `${line}。`)].join(''))
  } catch (error) {
    await load($)
    await update($, said, () => String((error as Error).message))
  }
  await update($, asking, () => null)
}

/** 読む画面を、いつものブラウザで開く。このフォルダに決めた wiki が開く。 */
async function browse($: EngineInterface): Promise<void> {
  await update($, said, () => 'ブラウザで開いています…')
  let out: string
  try {
    out = await admin($, ['wiki.py', 'browse', '--clicked'])
  } catch (error) {
    out = String((error as Error).message)
  }
  await update($, said, () => out.replace(/^state: \S+\s*/, ''))
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: NAME, description: 'LLM Wiki をブラウザで開く。設定(書き方・使う所・フォルダごとの wiki)を変える' })
    return next(e)
  })

  on('command.run', { command: NAME }, async $ => {
    await load($)
    const { isPlaced } = await $.ui.open({ id: NAME, title: TITLE })
    return { text: isPlaced ? '設定を開きました。' : await admin($, ['wiki.py', 'settings']) }
  })

  on('ui.render', { component: 'Pane', requestId: NAME }, async ($, e) => {
    const { Box, Button, Select, Text } = $.ui.resolve(e)
    const [now, message, wish] = [await read($, shown), await read($, said), await read($, asking)]
    if (!now) return <Box flexDirection="column" gap={1}><Text>{message || '読み込んでいます…'}</Text><Button key="again" onPress={() => load($)}>もう一度読む</Button></Box>

    const named = (rows: string[][]) => rows.map(([value = '', label = '']) => ({ value, label }))
    const choice = (name: 'write' | 'everywhere' | 'submit', title: string, value: string, set: (value: string) => WikiChange) => (
      <Box flexDirection="column">
        <Select key={name} label={title} options={named(now.choices[name])} value={value} onSelect={picked => change($, set(picked))} />
        <Text dimColor>{now.choices[name].find(([v]) => v === value)?.[2] ?? ''}</Text>
      </Box>
    )
    const wikis = now.wikis.map(url => ({ value: url, label: now.names[url] ?? url }))
    const folder = (rule: FolderRule) => (
      <Box flexDirection="column">
        <Text>{rule.path}</Text>
        <Box gap={2} flexWrap="wrap">
          {rule.used && now.wikis.length > 1 && <Select key={`wiki ${rule.path}`} label="wiki" options={[{ value: '-', label: rule.above?.wiki ? `上のフォルダと同じ(${now.names[rule.above.wiki] ?? rule.above.wiki})` : 'いつもの wiki' }, ...wikis]} value={rule.wiki || '-'}
            onSelect={wiki => change($, { folder: { path: rule.path, wiki: wiki === '-' ? '' : wiki } })} />}
          {rule.used && <Select key={`write ${rule.path}`} label="書き方" options={[{ value: '-', label: rule.above?.write ? `上のフォルダと同じ(${now.choices.write.find(([v]) => v === rule.above?.write)?.[1] ?? ''})` : 'いつもの書き方' }, ...named(now.choices.write)]} value={rule.write || '-'}
            onSelect={write => change($, { folder: { path: rule.path, write: write === '-' ? '' : write } })} />}
          <Button key={`off ${rule.path}`} onPress={() => change($, { folder: { path: rule.path, off: rule.used } })}>{rule.used ? '使わないことにする' : '使うことにする'}</Button>
          <Button key={`forget ${rule.path}`} onPress={() => change($, { forget: rule.path })}>設定を消す</Button>
        </Box>
      </Box>
    )
    const here = await $.session.cwd()
    return (
      <Box flexDirection="column" gap={1}>
        <Box><Button key="browse" onPress={() => browse($)}>wiki をブラウザで開く</Button></Box>
        {message !== '' && <Text color="suggestion">{message}</Text>}
        {wish && <Box flexDirection="column">
          {wish.told.map(line => <Text color="warning">{line}</Text>)}
          <Box gap={2}>
            <Button key="yes" onPress={() => change($, wish.set, true)}>変える</Button>
            <Button key="no" onPress={() => update($, asking, () => null)}>やめる</Button>
          </Box>
        </Box>}
        {choice('write', '新しいページの書き方', now.write, write => ({ write }))}
        {choice('everywhere', 'AI が自分から使う所', now.everywhere ? 'on' : 'off', value => ({ everywhere: value === 'on' }))}
        {choice('submit', 'いつ公開するか', now.submit, submit => ({ submit }))}
        {now.wikis.length > 1 && <Select key="default" label="いつもの wiki" options={wikis} value={now.wikis[0]} onSelect={url => change($, { wikis: [url, ...now.wikis.filter(u => u !== url)] })} />}
        <Text bold>フォルダごとの設定(その下にも効く)</Text>
        {now.folders.map(folder)}
        {here && !now.folders.some(rule => rule.path === here) && <Button key="here" onPress={() => change($, { folder: { path: here } })}>{`このフォルダを足す(${here})`}</Button>}
      </Box>
    )
  })
}

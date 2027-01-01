// Claude Code の pane に、設定の画面を出す。中身は、ブラウザの画面(plugin/browse/settings.html)と同じコマンドで読み書きする。
// セッションの初めに、AI への短い案内も渡す(Copilot では、com.github.copilot/hooks/hooks.json が同じことをする)。
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { FolderRule, WikiChange, WikiProject, WikiRules, WikiSettings, WikiState } from '../types'

const NAME = 'wiki-settings'  // 同じ名前のスキルをプラグインに置くと、登録を断られる
const TITLE = 'LLM Wiki の設定'
const shown = atom({ plugin: 'llm-wiki', key: 'settings' } as const, null, { shape: 'settings-1' })
const said = atom({ plugin: 'llm-wiki', key: 'said' } as const, '', { shape: 'said-1' })
const states = atom({ plugin: 'llm-wiki', key: 'states' } as const, [], { shape: 'states-1' })
const project = atom({ plugin: 'llm-wiki', key: 'project' } as const, null, { shape: 'project-1' })
const typed = atom({ plugin: 'llm-wiki', key: 'typed' } as const, {}, { shape: 'typed-1' })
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

/** AI への短い案内。渡すかどうかも、中身も、session_guide.py が決める。渡さないときと、動かせないときは空。 */
async function guide($: EngineInterface): Promise<string> {
  const cwd = await $.session.cwd()
  for (const python of ['python', 'python3']) {
    try {
      const { exitCode, stdout } = await $.process.run([python, `${$.plugin.root}/scripts/session_guide.py`, 'claude'], { stdin: JSON.stringify({ cwd }), timeoutMs: 10_000, env: { PYTHONUTF8: '1' } })
      if (exitCode === 0) return stdout.trim() ? String(JSON.parse(stdout).additionalContext ?? '') : ''
    } catch {
      // この名前の Python が無いか、返事が遅い。次を試す
    }
  }
  return ''
}

async function call<T = WikiSettings>($: EngineInterface, args: string[], stdin?: string): Promise<T> {
  const out = await admin($, ['wiki_admin.py', 'settings', '--json', ...args], stdin)
  if (!out.startsWith('{')) throw new Error(out.replace(/^state: \S+\s*/, ''))
  return JSON.parse(out) as T
}

/** 画面から頼む操作 1 つ。頼み方と返事は、ブラウザの画面と同じ。 */
const ask = <T,>($: EngineInterface, asked: Record<string, unknown>, yes = false): Promise<T> => call<T>($, ['--file', '-', ...(yes ? ['--yes'] : [])], JSON.stringify(asked))

const load = async ($: EngineInterface): Promise<void> => {
  try {
    const now = await call($, [])
    await update($, shown, () => now)
    await update($, said, () => '')
    await update($, states, () => [])
    await update($, project, () => null)
  } catch (error) {
    await update($, shown, () => null)
    await update($, said, () => String((error as Error).message))
  }
}

/** 選んだら、その場で書く。ためてあった書き込みが公開されるときだけ、先に確かめる。 */
async function change($: EngineInterface, set: WikiChange, sure = false, done = set.everywhere === undefined ? '保存しました。' : '保存しました。AI への案内は、次に始めるセッションから効きます。'): Promise<void> {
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
    await update($, said, () => done)
  } catch (error) {
    await load($)
    await update($, said, () => String((error as Error).message))
  }
  await update($, asking, () => null)
}

/** 時間のかかる操作。動いている間は、そう出す。だめなら理由を出して、false を返す。 */
async function act($: EngineInterface, doing: string, work: () => Promise<string>): Promise<boolean> {
  await update($, said, () => doing)
  let [after, done] = ['', true]
  try {
    after = await work()
  } catch (error) {
    [after, done] = [String((error as Error).message), false]
  }
  await update($, said, () => after)
  return done
}

const UNREAD = { started: false, unread: true, scopes: [], rules: null, waiting: false, rewritten: null, public: '' }


/** wiki の様子と、いまのフォルダのプロジェクトの設定を確かめる。通信するので、開いたときには動かさない。 */
async function check($: EngineInterface, wikis: string[]): Promise<void> {
  const found = await Promise.all(wikis.map(wiki => ask<WikiState>($, { do: 'wiki', wiki }).catch((error): WikiState => ({ ...UNREAD, wiki, problem: String((error as Error).message) }))))  // 1 つを読めなくても、ほかは出す
  const folder = await $.session.cwd()
  const here = folder ? await ask<WikiProject>($, { do: 'project', folder }).catch(() => null) : null
  await update($, states, () => found)
  await update($, project, () => here && (here.foreign ? { ...here, was: here.wiki, wiki: '', scope: '' } : { ...here, wiki: here.wiki || wikis[0] || '' }))
}

const CONFIRM = 'ページが確定になる条件'
/** 方針の要点(見出しでない、初めの行)。 */
const gist = (text: string): string => text.split('\n').map(line => line.replace(/^[\s>*+-]+/, '')).filter(line => line && !line.startsWith('#')).slice(0, 2).join(' / ')

const begin = ($: EngineInterface) => act($, 'つないでいます…', async () => {
  const { url = '', user = '' } = await read($, typed)
  const after = await ask<WikiSettings & { wiki: string }>($, { do: 'register', wiki: url, user }, true)
  await update($, shown, () => after)
  await check($, after.wikis)
  return ['使えるようになりました。', ...(after.told ?? []).map(line => `${line}。`)].join('')
})

/** wiki を変える操作。返事は、変わった後の様子。 */
const alter = ($: EngineInterface, doing: string, done: string, asked: Record<string, unknown> & { wiki: string }) => act($, doing, async () => {
  const put = (after: WikiState) => update($, states, all => all.map(one => one.wiki === after.wiki ? after : one))
  let after: WikiState & { told?: string[] }
  try {
    after = await ask<WikiState & { told?: string[] }>($, asked, true)
  } catch (error) {
    await ask<WikiState>($, { do: 'wiki', wiki: asked.wiki }).then(put, () => {})  // この PC にだけ残ったか、ほかの人が決まりを変えたか。今の様子を出し直す
    throw error
  }
  await put(after)
  return [done, ...(after.told ?? []).map(line => `${line}。`)].join('')
})

/** プロジェクトの設定。まず、変わるファイルを見せる。 */
const place = ($: EngineInterface, yes: boolean) => act($, yes ? '書いています…' : '確かめています…', async () => {
  const now = await read($, project)
  if (!now) return ''
  const after = await ask<WikiProject>($, { do: 'project', folder: now.folder, wiki: now.wiki, scope: now.scope, write: now.write }, yes)
  await update($, project, () => yes ? { ...after, changed: [] } : { ...after, was: now.was })
  return yes ? '書きました。変わったファイルをコミットすると、ほかの人にも同じ設定が効きます。' : after.changed.length ? '' : '今の設定と同じなので、書くものはありません。'
})

/** 同じ設定の画面を、ブラウザで開く。 */
const wide = ($: EngineInterface) => act($, 'ブラウザで開いています…', () => admin($, ['wiki.py', 'settings']))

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
    await $.command.register({ name: NAME, description: 'LLM Wiki を使い始める・ブラウザで開く・設定(wiki・書き方・使う所・プロジェクト)を変える' })
    return next(e)
  })

  // 人の CLAUDE.md と同じ所に、同じ重さで入れる。会話を続けたときも、要約した後も、Claude Code が 1 つだけにそろえる
  on('prompt.context', async ($, e, next) => {
    const content = await guide($)
    if (!content) return next(e)
    if (e.instructionFiles) return next({ ...e, instructionFiles: [...e.instructionFiles, { path: `${$.plugin.root}/scripts/session_guide.py`, kind: 'user', content }] })
    const below = await next(e)  // ほかの mod が文を書き換えていて、ファイルとしては足せない
    return { ...below, blocks: [...below.blocks, { name: 'llmWiki', text: content }] }
  })

  on('command.run', { command: NAME }, async $ => {
    await load($)
    await update($, typed, all => ({ ...all, tab: '', 'fold project': '', 'fold folders': '' }))
    const { isPlaced } = await $.ui.open({ id: NAME, title: TITLE })
    return { text: isPlaced ? '設定を開きました。' : await admin($, ['wiki.py', 'settings']) }
  })

  on('ui.render', { component: 'Pane', requestId: NAME }, async ($, e) => {
    const { Box, Button, Input, Text } = $.ui.resolve(e)
    const [now, message, wish] = [await read($, shown), await read($, said), await read($, asking)]
    if (!now) return <Box flexDirection="column" gap={1}><Text>{message || '読み込んでいます…'}</Text><Button key="again" onPress={() => load($)}>もう一度読む</Button></Box>

    if (!now.ready) {
      const words = await read($, typed)
      const field = (key: string, label: string, placeholder: string) => <Input key={key} label={label} placeholder={placeholder} value={words[key] ?? ''} submitLabel="つなぐ"
        onInput={text => update($, typed, all => ({ ...all, [key]: text }))} onSubmit={async text => {
          await update($, typed, all => ({ ...all, [key]: text }))
          await begin($)
        }} />
      return <Box flexDirection="column" gap={1}>
        <Text bold>LLM Wiki を使い始める</Text>
        <Text>AI が作業の中で確かめた知見を、この wiki に溜めます。次に入れるリポジトリが、知見の保存先です。これから、作業で得た記録(コマンドの出力など)を、ここへ送るようになります。</Text>
        {now.problem ? <Text color="warning">{`今の設定を読めないので、作り直します(元の中身は、名前を変えて残します)。${now.problem}`}</Text> : null}
        {field('url', 'ページのリポジトリの URL', 'https://github.com/<持ち主>/<名前>')}
        {field('user', 'GitHub のユーザー名', 'gh にログインしていれば、空のまま')}
        {message !== '' && <Text color="suggestion">{message}</Text>}
        <Box gap={2}>
          <Button key="register" onPress={() => begin($)}>つないで始める</Button>
          <Button key="wide" onPress={() => wide($)}>ブラウザで設定する</Button>
        </Box>
      </Box>
    }

    /** 選ぶ欄。携帯のアプリには無いことがあるので、ボタンで並べる。 */
    const Pick = (key: string, label: string, options: { value: string; label: string }[], value: string, onSelect: (value: string) => unknown) => {
      if (e.surface === 'mobile') {
        return <Box flexDirection="column">
          <Text>{label}</Text>
          <Box gap={1} flexWrap="wrap">{options.map(one => <Button key={`${key} ${one.value}`} onPress={() => onSelect(one.value)}>{one.value === value ? `✓ ${one.label}` : one.label}</Button>)}</Box>
        </Box>
      }
      const { Select } = $.ui.resolve(e)
      return <Select key={key} label={label} options={options} value={value} onSelect={onSelect} />
    }
    const named = (rows: string[][]) => rows.map(([value = '', label = '']) => ({ value, label }))
    const choice = (name: 'write' | 'everywhere' | 'submit', title: string, value: string, set: (value: string) => WikiChange, rows = now.choices[name]) => (
      <Box flexDirection="column">
        {Pick(name, title, named(rows).map(one => ({ ...one, value: one.value || '-' })), value || '-', picked => change($, set(picked === '-' ? '' : picked)))}
        <Text dimColor>{rows.find(([v]) => v === value)?.[2] ?? ''}</Text>
      </Box>
    )
    const wikis = now.wikis.map(url => ({ value: url, label: now.names[url] ?? url }))
    const folder = (rule: FolderRule) => (
      <Box flexDirection="column">
        <Text>{rule.path}</Text>
        <Box gap={2} flexWrap="wrap">
          {rule.used && now.wikis.length > 1 && Pick(`wiki ${rule.path}`, '保存先', [{ value: '-', label: rule.above?.wiki ? `上のフォルダと同じ(${now.names[rule.above.wiki] ?? rule.above.wiki})` : 'ふだんの保存先' }, ...wikis], rule.wiki || '-',
            wiki => change($, { folder: { path: rule.path, wiki: wiki === '-' ? '' : wiki } }))}
          {rule.used && Pick(`write ${rule.path}`, '書き方', [{ value: '-', label: rule.above?.write ? `上のフォルダと同じ(${now.choices.write.find(([v]) => v === rule.above?.write)?.[1] ?? ''})` : 'ふだんの書き方' }, ...named(now.choices.write)], rule.write || '-',
            write => change($, { folder: { path: rule.path, write: write === '-' ? '' : write } }))}
          <Button key={`off ${rule.path}`} onPress={() => change($, { folder: { path: rule.path, off: rule.used } })}>{rule.used ? '使わないことにする' : '使うことにする'}</Button>
          <Button key={`forget ${rule.path}`} onPress={() => change($, { forget: rule.path })}>設定を消す</Button>
        </Box>
      </Box>
    )
    const here = await $.session.cwd()
    const [found, plan] = [await read($, states), await read($, project)]
    const words = await read($, typed)
    const type = (part: Record<string, string>) => update($, typed, all => ({ ...all, ...part }))
    const hint = (by: string) => now.choices.confirm_by.find(([v]) => v === by)?.[2] ?? ''
    /** 確定の条件。全員に効くので、選んだだけでは書かない。 */
    const confirm = (url: string, rules: WikiRules) => {
      const [by, count] = [words[`by ${url}`] || rules.confirm_by, Number(words[`count ${url}`] || rules.min_verifications)]
      const counts = [...new Set([1, 2, 3, rules.min_verifications])].sort((a, b) => a - b).map(n => ({ value: String(n), label: `${n} 人` }))
      const clear = () => type({ [`by ${url}`]: '', [`count ${url}`]: '' })
      const save = async () => {
        await alter($, '変えています…', '確定の条件を変えました。この wiki を使う全員に効きます。', { do: 'confirm', wiki: url, confirm_by: by, min_verifications: count, mark: rules.marks['wiki.config.json'] ?? '' })
        await clear()  // できなかったときも、今の条件を出し直す
      }
      return <Box flexDirection="column">
        {Pick(`confirm ${url}`, CONFIRM, named(now.choices.confirm_by), by, picked => type({ [`by ${url}`]: picked }))}
        <Text dimColor>{hint(by)}</Text>
        {Pick(`count ${url}`, '確定に要る、確かめた人の数', counts, String(count), picked => type({ [`count ${url}`]: picked }))}
        <Text dimColor>同じ人が何度確かめても、1 人と数えます。</Text>
        {(by !== rules.confirm_by || count !== rules.min_verifications) && <Box gap={2}><Button key={`save confirm ${url}`} onPress={save}>確定の条件を変える(全員に効く)</Button><Button key={`leave confirm ${url}`} onPress={clear}>やめる</Button></Box>}
      </Box>
    }
    /** 書くこと・書かないことの方針。決めないのがふつうなので、畳んでおく。 */
    const policy = ({ wiki: url, scopes }: WikiState, rules: WikiRules) => {
      const written = Object.entries(rules.policies)
      const picked = words[`policy ${url}`] ?? ''
      const scope = scopes.includes(picked) ? picked : written[0]?.[0] ?? 'common'
      const [text, seen] = [`policy text ${url} ${scope}`, `policy mark ${url} ${scope}`]
      const mark = rules.marks[`rules/${scope}.md`] ?? ''
      const beaten = words[text] !== undefined && words[seen] !== mark  // 書いている間に、ほかの人が変えた
      const latest = async () => (await read($, states)).find(one => one.wiki === url)?.rules?.marks[`rules/${scope}.md`] ?? ''
      const typing = async (value: string) => {
        const from = await latest()  // 保存できた直後の、まだ描き直していない欄からも来る
        await update($, typed, all => ({ ...all, [`policy ${url}`]: scope, [text]: value, [seen]: all[seen] ?? from }))  // scope も残す(ほかの scope に方針が増えても、書いている欄を替えない)
      }
      const save = async (value: string) => {
        await typing(value)
        const done = await alter($, '保存しています…', '保存しました。この wiki を使う全員に効きます。', { do: 'policy', wiki: url, name: scope, text: value, mark: beaten ? mark : words[seen] ?? mark })
        if (!done) return  // 書いた文章を残す
        const saved = await latest()
        await update($, typed, all => {
          if (all[text] !== value) return { ...all, [seen]: saved }  // 送った後に打った続きは残す
          const { [text]: _text, [seen]: _seen, ...rest } = all
          return rest
        })
      }
      const bare = e.surface === 'mobile'  // 携帯のアプリには、打つ欄が出ないことがある
      const open = !bare && words[`open ${url}`] === '1'
      return <Box flexDirection="column">
        {written.map(([name, body]) => <Text dimColor>{`書くことと書かないこと(${name}): ${gist(body)}`}</Text>)}
        {rules.problems.map(line => <Text color="warning">{line}</Text>)}
        {bare ? <Text dimColor>書くことと書かないこと(任意)は、ブラウザの設定で決めます。</Text>
          : <Box><Button key={`policy ${url}`} onPress={() => type({ [`open ${url}`]: open ? '' : '1' })}>{open ? '閉じる' : '書くことと書かないことを決める(任意)'}</Button></Box>}
        {open && <Box flexDirection="column">
          <Text dimColor>決めなくても使えます。決めると、AI は「書かないこと」に当たる知見を書かなくなります。空にして保存すると、無くなります。</Text>
          {scopes.length > 1 && Pick(`policy scope ${url}`, 'どのページのことか', scopes.map(name => ({ value: name, label: name === 'common' ? 'すべてのページ(common)' : `${name} に置くページ` })), scope, name => type({ [`policy ${url}`]: name }))}
          {beaten && <Text color="warning">{`書いている間に、ほかの人が変えました。今の中身は次のとおりです。保存すると、下の文章と入れ替わります。\n${rules.policies[scope] ?? '(消されました)'}`}</Text>}
          <Input key={text} label="書くことと、書かないこと" rows={6} value={words[text] ?? rules.policies[scope] ?? ''} submitLabel="保存" onInput={typing} onSubmit={save} />
          <Box><Button key={`save policy ${url}`} onPress={() => save(words[text] ?? rules.policies[scope] ?? '')}>保存する(全員に効く)</Button></Box>
        </Box>}
      </Box>
    }
    const top = (one: WikiState) => (
      <Box flexDirection="column">
        <Text>{now.names[one.wiki] ?? one.wiki}</Text>
        {one.problem !== '' && <Text color="warning">{one.unread ? one.problem : `最新を取り込めないので、手元の分で見せています(${one.problem})。`}</Text>}
        {one.waiting && <Text color="warning">最初の中身か scope を、まだ公開できていません。この PC に残してあり、次に wiki を使うときに、もう一度出します。</Text>}
      </Box>
    )
    /** 管理者のタブの、1 つの wiki。変えると、この wiki を使う全員に効く。 */
    const ruled = (one: WikiState) => (
      <Box flexDirection="column">
        {top(one)}
        {one.rewritten ? <Text>main の履歴が書き直されているので、ここは変えられません。先に「自分の設定」で確かめてください。</Text>
          : one.rules ? <Box flexDirection="column">{confirm(one.wiki, one.rules)}{policy(one, one.rules)}</Box>
          : one.started ? <Text>今の決まりを読めないので、変えられません。</Text>
          : one.unread ? null : <Text>このリポジトリは、まだ空です。「自分の設定」で最初の中身を入れると、変えられます。</Text>}
      </Box>
    )
    const wiki = (one: WikiState) => (
      <Box flexDirection="column">
        {top(one)}
        {one.public !== '' && <Text color="warning">{one.public}</Text>}
        {one.rewritten && <Box flexDirection="column">
          <Text color="warning">リポジトリの main の履歴が、書き直されています。取り込まずに止めてあり、読めるのは、この PC にある前の分だけです。書くのも止めてあります。何が無くなるかを見て、新しい履歴に合わせるかを決めるのは、ブラウザで開いた設定の画面で行います。</Text>
          <Box><Button key={`history ${one.wiki}`} onPress={() => wide($)}>ブラウザで確かめる</Button></Box>
        </Box>}
        {one.unread ? null : one.started ? <Text dimColor>{`scope: ${one.scopes.join('、')}`}</Text> : one.rewritten ? null : <Box flexDirection="column">
          <Text>このリポジトリは、まだ空です。確定の条件を選んで、最初の中身を入れると、書き始められます。</Text>
          {Pick(`init by ${one.wiki}`, CONFIRM, [...(words[`init ${one.wiki}`] ? [] : [{ value: '-', label: '選んでください' }]), ...named(now.choices.confirm_by)], words[`init ${one.wiki}`] || '-', by => type({ [`init ${one.wiki}`]: by === '-' ? '' : by }))}
          <Text dimColor>{hint(words[`init ${one.wiki}`] ?? '')}</Text>
          <Box><Button key={`init ${one.wiki}`} onPress={() => alter($, '入れています…', '最初の中身を入れました。', { do: 'init', wiki: one.wiki, confirm_by: words[`init ${one.wiki}`] ?? '' })}>最初の中身を入れる</Button></Box>
        </Box>}
        {one.started && one.rules && <Text dimColor>{`確定の条件: ${now.choices.confirm_by.find(([v]) => v === one.rules?.confirm_by)?.[1] ?? ''}、${one.rules.min_verifications} 人${one.rewritten ? '' : '(変えるのは「管理者」)'}`}</Text>}
      </Box>
    )
    const mine = found.find(one => one.wiki === plan?.wiki)
    const set = (part: Partial<WikiProject>) => update($, project, now => now && { ...now, ...part, changed: [], exposed: '' })
    const look = () => act($, '確かめています…', () => check($, now.wikis).then(() => ''))
    const again = <Button key="check" onPress={look}>{found.length ? 'もう一度確かめる' : '今の様子を見る'}</Button>
    /** 要る人にだけ、開いて見せる。人が開け閉めしたら、それに従う。 */
    const unfolded = (name: string, needed: boolean) => (words[`fold ${name}`] || (needed ? 'open' : 'shut')) === 'open'
    const [placing, foldered] = [unfolded('project', !now.everywhere), unfolded('folders', now.folders.length > 0 || now.wikis.length > 1)]
    const fold = (name: string, title: string, open: boolean, opening?: () => Promise<unknown>) => <Box><Button key={`fold ${name}`} onPress={async () => {
      await type({ [`fold ${name}`]: open ? 'shut' : 'open' })
      if (!open) await opening?.()
    }}>{`${open ? '▾' : '▸'} ${title}`}</Button></Box>
    const admins = words.tab === 'admin'
    const tab = (name: string, label: string, chosen: boolean) => <Button key={`tab ${name}`} onPress={async () => {
      await type({ tab: name })
      if (name === 'admin' && !found.length) await look()  // 今の決まりを読むまで、出すものが無い
    }}>{chosen ? `✓ ${label}` : label}</Button>
    const head = <Box flexDirection="column" gap={1}>
      <Box><Button key="browse" onPress={() => browse($)}>wiki をブラウザで開く</Button></Box>
      <Box gap={2}>{tab('mine', '自分の設定', !admins)}{tab('admin', '管理者', admins)}</Box>
      {message !== '' && <Text color="suggestion">{message}</Text>}
    </Box>
    if (admins) {
      return <Box flexDirection="column" gap={1}>
        {head}
        <Text>変えると、その wiki を使う全員に効きます。wiki を管理する人が変えてください。</Text>
        {found.map(ruled)}
        <Box gap={2} flexWrap="wrap">{again}<Button key="wide" onPress={() => wide($)}>scope を足す(ブラウザで設定する)</Button></Box>
      </Box>
    }
    return (
      <Box flexDirection="column" gap={1}>
        {head}
        {wish && <Box flexDirection="column">
          {wish.told.map(line => <Text color="warning">{line}</Text>)}
          <Box gap={2}>
            <Button key="yes" onPress={() => change($, wish.set, true)}>変える</Button>
            <Button key="no" onPress={() => update($, asking, () => null)}>やめる</Button>
          </Box>
        </Box>}
        <Text bold>AI の動き方</Text>
        {choice('write', '新しいページの書き方', now.write, write => ({ write }), [...now.choices.mine, ...now.choices.write])}
        {choice('everywhere', 'AI が自分から使う所', now.everywhere ? 'on' : 'off', value => ({ everywhere: value === 'on' }))}
        {choice('submit', 'いつ公開するか', now.submit, submit => ({ submit }))}
        <Text bold>知見の保存先</Text>
        <Text dimColor>AI が確かめた知見を読み書きする、Git リポジトリです。</Text>
        {found.length ? found.map(wiki) : wikis.map(one => <Text>{one.label}</Text>)}
        {now.wikis.length > 1 && Pick('default', 'ふだんの保存先', wikis, now.wikis[0] ?? '', url => change($, { wikis: [url, ...now.wikis.filter(u => u !== url)] }))}
        {now.wikis.length > 1 && <Text dimColor>フォルダやプロジェクトで、保存先を決めていないときに使います。</Text>}
        <Box gap={2} flexWrap="wrap">
          {again}
          <Button key="wide" onPress={() => wide($)}>保存先を追加する・外す(ブラウザで設定する)</Button>
        </Box>
        <Text bold>フォルダやプロジェクトごとに変える</Text>
        <Text dimColor>{now.everywhere ? 'ふつうは要りません。決めていない所では、上の設定が効きます。' : '今は、設定を置いたプロジェクトでだけ、AI が自分から wiki を使います。'}</Text>
        {fold('project', 'このプロジェクトの設定', placing, async () => { if (!plan) await look() })}
        {placing && !(mine?.started || plan?.was) && <Text dimColor>{plan ? '上の保存先を読めて、最初の中身が入っていると、決められます。' : found.length ? 'このフォルダは、プロジェクトとして使えないか、読めません。' : '「今の様子を見る」を押すと出ます。'}</Text>}
        {placing && plan && (mine?.started || plan.was) && <Box flexDirection="column">
          <Text>{plan.folder}</Text>
          <Text dimColor>{[plan.exists ? 'もう設定があります。' : 'まだ設定がありません。', plan.problem && `今の設定は使えません(${plan.problem})。`, ...plan.notes.map(line => `${line}。`)].join('')}</Text>
          {plan.was && <Text color="warning">{`今の設定の保存先(${plan.was})は、この PC に登録していません。使ってよいリポジトリなら、先にブラウザの設定で追加してください。ここで別の保存先を選ぶと、このプロジェクトを使う全員の設定が替わります。`}</Text>}
          {(now.wikis.length > 1 || plan.was) ? Pick('project wiki', '保存先', plan.wiki ? wikis : [{ value: '-', label: '選んでください' }, ...wikis], plan.wiki || '-', wiki => set({ wiki: wiki === '-' ? '' : wiki, scope: '' })) : <Text>{`保存先: ${now.names[plan.wiki] ?? plan.wiki}`}</Text>}
          {mine?.started && Pick('project scope', 'scope', [{ value: '-', label: '決めない(common だけを使う)' }, ...new Set([...(mine?.scopes ?? []), plan.scope].filter(name => name && name !== 'common'))].map(one => typeof one === 'string' ? { value: one, label: one } : one), plan.scope || '-', scope => set({ scope: scope === '-' ? '' : scope }))}
          {mine?.started && Pick('project write', '新しいページの書き方', [{ value: '-', label: '決めない' }, ...named(now.choices.write)], plan.write || '-', write => set({ write: write === '-' ? '' : write }))}
          {mine?.started && <Text dimColor>書き方は、自分で決めていない人にだけ、使われます。</Text>}
          {plan.exposed !== '' && <Text color="warning">{plan.exposed}</Text>}
          {plan.changed.map(line => <Text>{line}</Text>)}
          {mine?.started && <Box>{plan.changed.length ? <Button key="write files" onPress={() => place($, true)}>このとおりに書く</Button> : <Button key="preview" onPress={() => place($, false)}>書くファイルを見る</Button>}</Box>}
        </Box>}
        {fold('folders', 'フォルダごとの設定(その下にも効く)', foldered)}
        {foldered && now.folders.map(folder)}
        {foldered && here && !now.folders.some(rule => rule.path === here) && <Button key="here" onPress={() => change($, { folder: { path: here } })}>{`このフォルダを足す(${here})`}</Button>}
      </Box>
    )
  })
}

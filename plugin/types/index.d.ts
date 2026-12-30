/** off は、決めていなければ null。used は、上のフォルダの設定も合わせて、wiki を使うか。 */
export type FolderRule = { path: string; wiki: string; write: string; off: boolean | null; used: boolean; above?: { wiki?: string; write?: string } }
/** ready でなければ、まだ使う wiki を決めていない(ほかの項目は無い)。 */
export type WikiSettings = {
  ready: boolean
  problem?: string
  write: string
  submit: string
  everywhere: boolean
  wikis: string[]
  folders: FolderRule[]
  names: Record<string, string>
  mark: string
  /** PC 全体で使うために、前の版が置いた案内のファイルのうち、残っているもの。 */
  old_guides: string[]
  /** mine は、本人の書き方でだけ選べるもの(決めない)。write と合わせて使う。 */
  choices: { mine: string[][]; write: string[][]; everywhere: string[][]; submit: string[][]; confirm_by: string[][] }
  told?: string[]
  kept?: string[]
}
/** この wiki だけの決まり。policies は、方針のある scope だけ。marks は、書き換えるときに渡す、見ていた中身の印(ファイルごと)。 */
export type WikiRules = { confirm_by: string; min_verifications: number; policies: Record<string, string>; marks: Record<string, string>; problems: string[] }
/** main の履歴が書き直されて止まっているとき、合わせると無くなるもの。lost は、比べられなければ null。 */
export type WikiRewritten = { mark: string; empty: boolean; lost: number | null; gone: string[]; gone_count: number; changed: string[]; changed_count: number; waiting: number }
/** 1 つの wiki の様子。rules は、まだ始めていないか、読めなければ null。public は、だれにでも読めるときの注意(ふだんは空)。 */
export type WikiState = { wiki: string; started: boolean; scopes: string[]; shut: string[]; rules: WikiRules | null; waiting: boolean; problem: string; rewritten: WikiRewritten | null; public: string; unread?: boolean }
/** プロジェクトの設定と、書くと変わるファイル。exposed は、公開のプロジェクトに非公開の wiki の場所を書くときの注意。old は、今の設定のまま比べた結果か。 */
export type WikiProject = { folder: string; exists: boolean; problem: string; notes: string[]; changed: string[]; exposed: string; old?: boolean; foreign: boolean; was?: string; wiki: string; scope: string; write: string }
/** 変えたい所だけ。 */
export type WikiChange = { write?: string; submit?: string; everywhere?: boolean; wikis?: string[]; folder?: Partial<FolderRule> & { path: string }; forget?: string }
export type WikiWish = { set: WikiChange; told: string[] }

declare module 'claude-code' {
  interface PluginState {
    'llm-wiki': { settings: Shaped<WikiSettings | null>; said: Shaped<string>; asking: Shaped<WikiWish | null>; states: Shaped<WikiState[]>; project: Shaped<WikiProject | null>; typed: Shaped<Record<string, string>> }
  }
}

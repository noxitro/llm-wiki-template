/** off は、決めていなければ null。used は、上のフォルダの設定も合わせて、wiki を使うか。 */
export type FolderRule = { path: string; wiki: string; write: string; off: boolean | null; used: boolean; above?: { wiki?: string; write?: string } }
export type WikiSettings = {
  write: string
  submit: string
  everywhere: boolean
  wikis: string[]
  folders: FolderRule[]
  names: Record<string, string>
  mark: string
  choices: { write: string[][]; everywhere: string[][]; submit: string[][] }
  told?: string[]
  kept?: string[]
}
/** 変えたい所だけ。 */
export type WikiChange = { write?: string; submit?: string; everywhere?: boolean; wikis?: string[]; folder?: Partial<FolderRule> & { path: string }; forget?: string }
export type WikiWish = { set: WikiChange; told: string[] }

declare module 'claude-code' {
  interface PluginState {
    'llm-wiki': { settings: Shaped<WikiSettings | null>; said: Shaped<string>; asking: Shaped<WikiWish | null> }
  }
}

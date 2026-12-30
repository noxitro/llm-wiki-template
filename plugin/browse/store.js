// サーバーとのやりとりと、開いている wiki の写し(全ページの短い項目とリンク)。

import { fold, keep } from './dom.js';

/** 開いている wiki。load() が中身を入れ替える。 */
export const wiki = { id: '', key: '', version: '', rows: [], by: new Map(), scopes: [], many: false, zones: new Map(), types: {}, user: '', registered: true, heading: '', needed: 1 };
/** どの wiki でも同じもの。呼び名は、検索の書き方と同じものを、サーバーから受け取る。 */
export const site = { wikis: [], user: '', version: '', states: {}, kinds: {}, fields: {}, flags: {}, signs: {} };

/** 見せてよい失敗。kind は、画面がすることを決めるための名前。 */
export class Problem extends Error {
  constructor(message, kind = 'error') {
    super(message);
    this.kind = kind;
  }
}

/** 値の組を、URL の `?` の後ろにする。空の値は入れない。一覧は、同じ名前をくり返す。 */
export function asked(params) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) for (const v of [value].flat()) if (v != null && v !== '' && v !== false) query.append(name, v);
  return query.size ? `?${query}` : '';
}

const rest = (time, signal) => new Promise((done, fail) => {
  const timer = setTimeout(done, time);
  signal?.addEventListener('abort', () => { clearTimeout(timer); fail(new DOMException('', 'AbortError')); }, { once: true });
});

/** サーバーに聞く。path は、wiki の中の名前(`page` など)か、`/` で始まる全体の名前。まだ読み込んでいるという返事なら、できるまで聞き直す。 */
export async function ask(path, params = {}, signal) {
  const url = `/api${path.startsWith('/') ? path : `/${encodeURIComponent(wiki.id)}/${path}`}${asked(params)}`;
  for (let wait = 150; ; wait = Math.min(1500, wait * 1.5)) {
    let reply;
    try {
      reply = await fetch(url, { headers: { 'X-Llm-Wiki': keep.get('token', '') }, cache: 'no-store', signal });
    } catch (error) {
      if (error.name === 'AbortError') throw error;
      throw new Problem('閲覧のサーバーが止まっています', 'stopped');
    }
    if (reply.ok) return reply.json();
    if (reply.status === 401) throw new Problem('この画面を開いたときの鍵が、もう使えません', 'locked');
    const body = await reply.json().catch(() => ({}));
    if (body.state !== 'loading') throw new Problem(body.message || `サーバーが答えられませんでした(${reply.status})`, body.state || 'error');
    await rest(wait, signal);
  }
}

// ---------------------------------------------------------------------------
// 全ページの写し
// ---------------------------------------------------------------------------

const HUES = 8;  // 見分けられる色の数。これより後ろは、灰色

/** ページの話題(scope の下の、初めのフォルダまで)。フォルダに入っていないページは、scope だけ。 */
export const subject = path => path.split('/').slice(0, -1).slice(0, 2).join('/');
/** 話題を、ページの多い順に。scope そのものは入れない。 */
function busiest(rows) {
  const count = new Map();
  for (const { path, state } of rows) if (state !== 'deprecated') count.set(subject(path), (count.get(subject(path)) ?? 0) + 1);
  return [...count].filter(([name]) => name.includes('/')).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).map(([name]) => name);
}
/** フォルダの色の番号(0 は灰色)。scope が 2 つ以上あれば scope ごと、1 つだけなら話題ごと。 */
export const zone = folder => wiki.zones.get(folder.split('/').slice(0, wiki.many ? 1 : 2).join('/')) ?? 0;

/** タグの、見せる名前。検索と同じく、大文字と小文字の違いは、同じものとみなす。 */
export const tagName = name => wiki.names.get(fold(name)) ?? name;

/** 読み直して、変わったページを返す(消えたページは、前の行のまま)。待つ間に別の wiki へ移っていたら、何も入れ替えない。 */
export async function load(id = wiki.id, signal) {
  const was = wiki.id;
  const found = await ask(`/${encodeURIComponent(id)}/wiki`, {}, signal);
  signal?.throwIfAborted();
  if (wiki.id !== was) throw new DOMException('', 'AbortError');
  const before = wiki.id === id ? wiki.by : null;
  Object.assign(wiki, found, { id });
  wiki.many = found.scopes.length > 1;
  wiki.zones = new Map((wiki.many ? found.scopes.map(s => s.name) : busiest(found.rows)).slice(0, HUES).map((name, i) => [name, i + 1]));
  wiki.by = new Map();
  wiki.names = new Map();
  for (const name of [...found.rows.flatMap(r => r.path.split('/').slice(1, -1)), ...found.rows.flatMap(r => r.tag)]) if (!wiki.names.has(fold(name))) wiki.names.set(fold(name), name);
  found.rows.forEach((row, i) => {
    row.i = i;
    row.folder = row.path.includes('/') ? row.path.slice(0, row.path.lastIndexOf('/')) : '';
    row.zone = zone(row.folder);
    row.labels = [...new Set([...row.folder.split('/').slice(1), ...row.tag].map(tagName))];  // タグと、話題(フォルダ)の名前。フォルダと同じ名前のタグは付けない決まりなので、数えるときと探すときは、一緒に見る
    row.out = [];
    row.in = [];
    wiki.by.set(row.path, row);
  });
  for (const [from, to] of found.edges) {
    found.rows[from].out.push(found.rows[to]);
    found.rows[to].in.push(found.rows[from]);
  }
  details.clear();
  words = null;
  if (!before) return [];
  const same = (a, b) => a && a.oid === b.oid && a.state === b.state && a.has.join() === b.has.join();
  return [...found.rows.filter(r => !same(before.get(r.path), r)), ...[...before.values()].filter(r => !wiki.by.has(r.path))];
}

/** 生きているページ。廃止のページは、まとめた先への案内か、使わないことにしたものなので、数えたり並べたりするときは除く。 */
export const alive = rows => rows.filter(r => r.state !== 'deprecated');
/** 本文を、まだ取り寄せられていないページの数。1 つでもある間は、「無い」と言い切らない。 */
export const unread = () => wiki.rows.filter(r => r.state === 'away').length;
/** 値で分けるときに、まだ値の分からないページを入れる所。 */
export const unknown = row => row.state === 'away' ? `(${site.states.away})` : '';

// ---------------------------------------------------------------------------
// 1 ページの中身
// ---------------------------------------------------------------------------

const details = new Map();
const KEPT = 80;

/** 一度読んだものと、先に読んでおいたものを覚えておく。wiki が変わったら、全部忘れる。 */
function remembered(key, get) {
  let found = details.get(key);
  if (!found) {
    found = get();
    found.catch(() => details.delete(key));
  }
  details.delete(key);  // 使った順に並べ直し、古いものから忘れる
  details.set(key, found);
  if (details.size > KEPT) details.delete(details.keys().next().value);
  return found;
}

/** まだ足りない返事(取り寄せられなかった、前の時点の分)は、覚えない。次に開いたときに、聞き直す。 */
const whole = (key, get, done) => remembered(key, get).then(got => {
  if (!done(got)) details.delete(key);
  return got;
});
export const detail = path => whole(`page ${path}`, () => ask('page', { path }), got => got.fetched);
export const near = path => whole(`near ${path}`, () => ask('near', { path }), got => got.ready);

/** 根拠の中身。まだ読んでいない分を、1 回にまとめて聞く(手元に無い分は、サーバーがまとめて取り寄せる)。 */
export function evidence(paths) {
  const missing = paths.filter(p => !details.has(`raw ${p}`));
  const asking = missing.length ? ask('evidence', { path: missing }) : null;
  missing.forEach((path, i) => remembered(`raw ${path}`, () => asking.then(all => all[i])));
  return Promise.all(paths.map(p => whole(`raw ${p}`, () => ask('evidence', { path: p }).then(all => all[0]), got => got.fetched || !got.there)));
}

// ---------------------------------------------------------------------------
// 素早く探す(題名・探すための語・場所)
// ---------------------------------------------------------------------------

let words = null;

/** 打つたびに動かすので、手元の写しだけで探す。本文まで探すのは、検索の画面。返すのは [{ row, by }] で、by は、題名でなく「探すための語」で当たったときの、その語。 */
export function guess(text, limit = 40) {
  words ??= wiki.rows.map(row => ({ row, title: fold(row.title), keys: row.keyword.map(fold), path: fold(row.path), rest: fold(`${row.description} ${row.tag.join(' ')}`) }));
  const parts = fold(text).split(/\s+/).filter(Boolean);
  if (!parts.length) return [];
  const found = [];
  for (const w of words) {
    if (w.row.state === 'deprecated' && !w.row.next) continue;  // 使わないことにしたページは、探しても出さない
    let score = w.row.state === 'deprecated' ? -5 : 0;
    let by = '';
    for (const part of parts) {
      const at = w.title.indexOf(part);
      const key = at < 0 ? w.keys.findIndex(k => k.includes(part)) : -1;
      const got = at === 0 ? 10 : at > 0 ? 8 : key >= 0 ? w.keys[key] === part ? 9 : 6 : w.path.includes(part) ? 5 : w.rest.includes(part) ? 3 : 0;
      if (!got) {
        score = -Infinity;
        break;
      }
      if (key >= 0) by ||= w.row.keyword[key];
      score += got;
    }
    if (score > -Infinity) found.push({ score, row: w.row, by });
  }
  return found.sort((a, b) => b.score - a.score || b.row.backlinks - a.row.backlinks || a.row.title.length - b.row.title.length).slice(0, limit);
}

/** 貼られたものが、ページの場所か URL(この画面・ほかの人の画面・GitHub のファイル)なら、そのページ。 */
export function pasted(text) {
  let path = text.trim();
  try {
    if (/^https?:/i.test(path)) path = decodeURIComponent(new URL(path).pathname);
  } catch { /* URL の形でなければ、場所として見る */ }
  path = path.replace(/^[([<]+|[)\]>]+$/g, '').replace(/\.md$/, '');
  const parts = path.split('/').filter(Boolean);
  for (let i = 0; i < parts.length - 1; i += 1) if (wiki.by.has(parts.slice(i).join('/'))) return wiki.by.get(parts.slice(i).join('/'));
  return null;
}

// ---------------------------------------------------------------------------
// 行き先
// ---------------------------------------------------------------------------

const encoded = path => path.split('/').map(encodeURIComponent).join('/');

/** 画面の URL。to('page/common/build/foo')、to('search', { q: 'tag:build' })。 */
export const to = (place = '', params = {}, at = '') => `/${encodeURIComponent(wiki.id)}/${encoded(place)}${asked(params)}${at ? `#${encodeURIComponent(at)}` : ''}`;

/** 本文の見出しの id。中身から作るので、画面の部品の id とぶつからないように、頭に印を付ける。 */
export const headingId = name => `h-${name}`;
export const pageUrl = (path, at = '', params = {}) => path.startsWith('raw/') ? to(path) : to(`page/${path}`, params, at && headingId(at));

/** GitHub にあるページの、ほかの人にも渡せる URL。GitHub に無い wiki では空。 */
export const github = path => /^github\.[^/]+\/[^/]+\/[^/]+$/.test(wiki.key) ? `https://${wiki.key}/blob/HEAD/wiki/${encoded(path)}.md` : '';

/** 検索の書き方で、項目に値を付ける。書き方の記号として読まれる値(空白、括弧、`-legacy`、`/W4/`、`line:1`)は、引用符で囲む。 */
export const term = (field, value) => {
  if (value.includes('"')) return `${field}:(${value.split('"').filter(s => s.trim()).map(s => `"${s.trim()}"`).join(' ')})`;
  return `${field}:${/[\s()[\]:：]|^[-/]|^OR$/.test(value) ? `"${value}"` : value}`;
};

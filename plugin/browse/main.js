// 画面の始まりと、外枠と、移動。
//
// 画面(VIEWS)は、行き先 { url, verb, name, params, signal } を受け取って、次の組を返す。signal は、その画面を離れると切れる。
//   title 名前(文字)/ heading 見出しの中身 / hidden 見出しを見せない / above 見出しの上 / body 本体 / aside 右の柱
//   guide { el, slot, open } 目次や絞り込み。右の柱が横にあればその先頭へ、無ければ slot へ置く。隠したり出したりしたら settle を知らせる
//   ready 高さが決まるまで待つもの / focus 着いたときに選ぶ所 / after() 置いた後にすること
//   update(行き先) 同じ画面の別の見方。false を返したら描き直す / renew(変わったページ) wiki が変わったとき、自分で直す画面だけが持つ。無ければ、知らせてから描き直す
//   trail() ここから開いたページに渡す、前後の並び { name, url, paths }

import { bare, editing, fill, h, icon, keep, later, number, retool, say, tool, typing } from './dom.js';
import * as card from './card.js';
import { care } from './care.js';
import { changes } from './changes.js';
import { find } from './find.js';
import { group, tags, types } from './group.js';
import { help } from './help.js';
import { bareWiki, home } from './home.js';
import { list } from './list.js';
import { map } from './map.js';
import { sawPage } from './mine.js';
import { go as visit, kept, remember, strayed } from './nav.js';
import { page } from './page.js';
import { empty, failed, plate, typeBoth } from './parts.js';
import { CTRL, chosen, openPrefs, singleKeys } from './prefs.js';
import { raw } from './proof.js';
import { openQuick } from './quick.js';
import { edge, side } from './side.js';
import { ask, load, Problem, site, to, unread, wiki } from './store.js';

const VIEWS = { '': home, page, raw, search: find, list, map, scope: group, folder: group, type: group, tag: group, person: group, types, tags, care, changes, help };
const WIDE = ['', 'search', 'list', 'map', 'types', 'tags', 'care'];  // wiki の全体を見る画面
const LOOK = 3000;   // 変わったかを聞く間隔
const AGAIN = 5000;  // 止まっているときに、聞き直す間隔
const narrow = matchMedia('(max-width: 47.5rem)');

const app = document.getElementById('app');
let frame = null;                    // 外枠の部品
let shown = null;                    // いま出ている画面
let route = null;                    // その行き先
let screen = new AbortController();  // 画面を離れたら切る
let coming = null;                   // いちばん新しい移動。次の移動が始まったら切る
let trouble = null;                  // サーバーに聞けないときの理由
let waited = new Map();              // 変わったが、まだ画面に出していないページ

// ---------------------------------------------------------------------------
// 始まり
// ---------------------------------------------------------------------------

/** 開くコマンドが URL に付けた 1 回だけの切符を、この画面の鍵に替える。履歴に残さないように、最初に消す。 */
async function enter() {
  const ticket = new URLSearchParams(location.hash.slice(1)).get('ticket');
  if (!ticket) return;
  history.replaceState(null, '', location.pathname + location.search);
  const reply = await fetch('/api/session', { method: 'POST', headers: { 'X-Llm-Wiki-Ticket': ticket } }).catch(() => null);
  if (reply?.ok) keep.set('token', (await reply.json()).token);
}

async function start() {
  await enter();
  try {
    Object.assign(site, await ask('/start'));
    if (!site.wikis.length) throw new Problem('この PC には、開ける wiki がまだありません', 'none');
    const { y } = kept();
    const made = await go(new URL(location));
    await made.ready;
    const at = y ? null : aimed(location);
    if (y) scrollTo({ top: y, behavior: 'instant' });  // 読み直しても、読んでいた所から
    at?.scrollIntoView({ behavior: 'instant' });
    if (document.activeElement === document.body) (made.focus || at)?.focus({ preventScroll: true });
  } catch (error) {
    stop(error);
    return;
  }
  globalThis.navigation?.addEventListener('navigate', follow);
  card.watch();
  document.addEventListener('keydown', shortcuts);
  addEventListener('storage', event => event.key === 'llm-wiki:token' && location.reload());
  addEventListener('scroll', later(() => remember({ y: Math.round(scrollY) }), 250), { passive: true });
  document.addEventListener('visibilitychange', () => document.hidden || look());
  look();
}

const WINDOWS = /win/i.test(navigator.userAgentData?.platform ?? navigator.platform);
// アイコンのある所。`~` は、PowerShell が開かずに渡すことがあるので、$HOME と書く
const DOOR = WINDOWS ? 'スタートメニューかデスクトップ' : CTRL === '⌘' ? 'ホームの「アプリケーション」' : 'アプリの一覧';
const AGAIN_BY = `${WINDOWS ? 'python' : 'python3'} "$HOME/.llm-wiki/open.pyw"`;

/** 1 つが開けなくても、ほかの wiki は読める。 */
const others = id => {
  const left = id ? site.wikis.filter(w => w.id !== id) : [];
  return left.length ? h('p', null, 'ほかの wiki: ', left.map((w, i) => [i ? '、' : null, h('a', { href: `/${encodeURIComponent(w.id)}/` }, w.id)])) : null;
};

/** 続けられないとき。何が起きたかと、直し方を出す。 */
function stop(error) {
  const HOW = {
    locked: ['サーバーが入れ替わったか、別のブラウザで開いた画面です。もう一度開くと、使えます。'],
    stopped: ['しばらく使わないと、自分で止まります。もう一度開くと、使えます。'],
    failed: ['ネットワークにつながっているかと、このリポジトリを読む権限があるかを確かめてください。GitHub なら、端末で gh auth login と gh auth setup-git を動かすと、直ることがあります。'],
    none: ['設定の画面で、知見の保存先を決めると、読めるようになります。'],
  };
  const how = HOW[error.kind];
  frame = null;
  fill(app, h('main', { id: 'main', class: 'alone', tabindex: -1 }, h('h1', null, icon('map'), 'LLM Wiki'), h('div', { class: 'empty', role: 'alert' }, h('p', { class: 'empty-title' }, error.message), how?.map(t => h('p', null, t)),
    ['locked', 'stopped'].includes(error.kind) ? [h('p', null, `開くには、${DOOR}の「LLM Wiki」を使うか、端末で次を動かします。`), h('pre', { class: 'record' }, h('code', null, AGAIN_BY))] : null,
    error.kind === 'none' ? h('p', null, h('a', { class: 'button', href: '/app/settings.html' }, '設定の画面を開く')) : null,
    error.detail ? h('pre', { class: 'record' }, h('code', null, error.detail)) : null, others(error.id),
    h('button', { type: 'button', on: { click: () => location.reload() } }, '読み直す'))));
  if (!(error instanceof Problem)) console.error(error);
}

// ---------------------------------------------------------------------------
// 移動
// ---------------------------------------------------------------------------

/** この画面の中のリンクは、読み込み直さずに中身だけを替える。使えないブラウザでは、ふつうの移動になる。 */
function follow(event) {
  const { destination, navigationType: type } = event;
  if (!event.canIntercept || event.hashChange || event.downloadRequest !== null || event.formData || type === 'reload') return;
  if (type !== 'traverse' && destination.sameDocument) return;  // 見方を URL に写しただけ(nav.js の write)
  const url = new URL(destination.url);
  if (/^\/(app|api)\//.test(url.pathname)) return;
  if (!frame) return;
  const link = type === 'push' ? (event.sourceElement ?? document.activeElement)?.closest?.('#main a[href], .aside a[href]') : null;
  const trail = link?.closest('[data-trail]') && shown?.trail ? { key: navigation.currentEntry.key, ...shown.trail() } : null;
  if (type === 'push') remember({ y: Math.round(scrollY) });
  if (link) remember({ from: link.getAttribute('href') });  // 戻ったときに、たどったリンクを選んでおく
  event.intercept({ focusReset: 'manual', handler: async () => {
    const { y } = kept();
    if (trail) remember({ trail });
    card.close();
    drawer(false);
    try {
      const made = await go(url, event.signal);
      const back = type === 'traverse';
      if (back) await made.ready;  // 戻す位置は、中身がそろってから決まる
      else if (!made.stays) event.scroll();
      if (event.signal.aborted) return;
      if (back && made.stays && y !== undefined) scrollTo({ top: y, behavior: 'instant' });  // 中身を替えた直後は、ブラウザに任せると、替える前の所に残る
      arrive(made, url, back && kept().from);
    } catch (error) {
      if (error.name !== 'AbortError') stop(error);
    }
  } });
}

/** 着いた所を、キーと読み上げにも伝える。 */
function arrive(made, url, from) {
  if (made.stays) return;
  (from && trod(from) || made.focus || aimed(url) || frame.main.querySelector('h1'))?.focus({ preventScroll: true });
}

/** 戻ったときの、たどったリンク。たたんだ中にしか無ければ、開く。 */
function trod(from) {
  const all = [...frame.el.querySelectorAll('#main a[href], .aside a[href]')].filter(a => a.getAttribute('href') === from);
  const link = all.find(a => a.checkVisibility()) ?? all[0];
  for (let box = link?.closest('details'); box; box = box.parentElement.closest('details')) box.open = true;
  return link?.checkVisibility() ? link : null;
}

/** URL の # が指す見出し。 */
const aimed = url => url.hash ? document.getElementById(decode(url.hash.slice(1))) : null;

function decode(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** 行き先の画面を出す。 */
async function go(url, signal) {
  const [id, verb = '', ...rest] = url.pathname.slice(1).split('/').map(decode);
  const wanted = site.wikis.find(w => w.id === id) ?? (id ? null : site.wikis.find(w => w.id === keep.get('last', '')) ?? site.wikis[0]);
  const life = new AbortController();
  if (coming !== screen) coming?.abort();  // 「もう一度」のような、履歴に残らない読み直しも、追い越されたら捨てる
  coming = life;
  signal?.addEventListener('abort', () => screen !== life && life.abort());  // 描く前に、ほかへ移った
  const next = { url, verb, name: rest.join('/').replace(/\/$/, ''), params: url.searchParams, signal: life.signal };
  if (!wanted) {
    frame ??= build();
    if (!frame.el.isConnected) fill(app, frame.el);
    return draw({ title: 'wiki が見つかりません', body: empty(`「${id}」という wiki は、この PC にはありません`, h('ul', { class: 'plain' }, site.wikis.map(w => h('li', null, h('a', { href: `/${encodeURIComponent(w.id)}/` }, w.id))))) }, next, life);
  }
  if (wiki.id !== wanted.id) {
    await open(wanted.id, life.signal);
    shown = null;
    if (!id) history.replaceState(null, '', to() + url.search);
  }
  let made;
  try {
    if (shown?.update && route.verb === verb && route.name === next.name && await shown.update(next) !== false) {
      life.signal.throwIfAborted();
      route = next;
      title();
      return { ...shown, focus: null, stays: true };
    }
    frame.main.setAttribute('aria-busy', 'true');
    made = await (!Object.hasOwn(VIEWS, verb) ? lost : !wiki.rows.length && WIDE.includes(verb) ? bareWiki : VIEWS[verb])(next);
  } catch (error) {
    if (error.name === 'AbortError' || life.signal.aborted) throw new DOMException('', 'AbortError');
    if (['locked', 'stopped'].includes(error.kind) && !shown) throw error;
    if (!(error instanceof Problem)) console.error(error);
    made = error.kind === 'not_found' ? lost(next) : { title: '開けませんでした', body: failed(error, () => again()) };
  } finally {
    if (coming === life) frame?.main.removeAttribute('aria-busy');  // 途中でやめたときも。次の移動が始まっていれば、そちらが外す
  }
  if (life.signal.aborted) throw new DOMException('', 'AbortError');
  return draw(made, next, life);
}

function draw(made, next, life) {
  screen.abort();
  screen = life;
  shown = made;
  route = next;
  waited = new Map();
  frame.el.dataset.view = next.verb || 'home';
  fill(frame.main, made.above, h('h1', { tabindex: -1, class: made.hidden ? 'unseen' : null }, made.heading ?? made.title), made.body);
  fill(frame.aside, h('div', { class: 'guide-slot' }), made.aside);
  settle();
  title();
  address(next, made);
  frame.side.here(next.verb, next.name);
  notices();
  for (const table of frame.main.querySelectorAll('.sheet-of')) table.refit();  // 戻す位置は、表の高さが決まってから決まる
  made.after?.();
  if (next.verb === 'page' && wiki.by.has(next.name)) sawPage(wiki.by.get(next.name));
  return made;
}

/** 窓の題名と、柱の wiki の名前を、いま出しているものに合わせる。 */
function title() {
  document.title = `${bare(shown.title)} — ${wiki.id || 'LLM Wiki'}`;
  frame.side.settle();
}

/** いまの行き先を、読んでいる所を保って描き直す。 */
async function again() {
  const place = reading();
  shown = null;
  try {
    const made = await go(new URL(location));
    await made.ready;
    if (shown === made) place();
  } catch (error) {
    if (error.name !== 'AbortError') stop(error);
  }
}

function lost({ verb, name }) {
  const near = name ? name.split('/').at(-1).replaceAll('-', ' ') : '';
  if (name && ['type', 'tag', 'person'].includes(verb) && unread()) return { title: 'まだ分かりません', body: empty(`「${verb === 'type' ? typeBoth(name) : name}」のページがあるかは、まだ分かりません`, `本文を取り寄せられていないページが ${number(unread())} あります。つながると、もう一度取り寄せます。`) };
  return { title: 'ページが見つかりません', body: empty(name ? `「${name}」は、この wiki にありません` : 'この場所には、何もありません', '名前が変わったか、消されたのかもしれません。', h('p', null, h('a', { href: near ? to('search', { q: near }) : to() }, near ? `「${near}」で探す` : '入口へ')), verb === 'page' && name ? h('p', null, h('a', { href: to('changes', { path: name }) }, 'この場所の変更の記録を見る')) : null) };
}

/** 今読んでいる所(すぐ上の見出しからの距離)を覚え、差し替えた後に戻す。 */
function reading() {
  const head = [...frame.main.querySelectorAll(':is(h2, h3, h4)[id]')].findLast(el => el.getBoundingClientRect().top < 120);
  const off = head?.getBoundingClientRect().top;
  const top = scrollY;
  return () => {
    const same = head && document.getElementById(head.id);
    scrollTo({ top: same ? scrollY + same.getBoundingClientRect().top - off : top, behavior: 'instant' });
  };
}

// ---------------------------------------------------------------------------
// wiki を開く・最新に保つ
// ---------------------------------------------------------------------------

const STEPS = { wait: '始めています', clone: 'wiki を、この PC に写しています', read: 'ページを読んでいます' };

async function open(id, signal) {
  const note = h('p', { role: 'status' }, 'wiki を開いています…');
  const bar = h('progress', { 'aria-label': '進み具合' });
  for (let n = 0; ; n += 1) {
    const state = await ask(`/${encodeURIComponent(id)}/state`, {}, signal);
    if (state.failed && state.step !== 'ready') throw Object.assign(new Problem(`「${id}」を開けませんでした`, 'failed'), { detail: state.failed, id });
    if (state.step === 'ready') break;
    if (n === 2) {  // すぐ終わるときは、出さない
      frame = null;
      fill(app, h('main', { id: 'main', class: 'alone' }, h('h1', null, icon('map'), id), note, bar));
    }
    note.textContent = `${STEPS[state.step] ?? '開いています'}…${state.total ? ` ${number(state.done)} / ${number(state.total)}` : ''}`;
    if (state.total) Object.assign(bar, { max: state.total, value: state.done });
    await new Promise(done => setTimeout(done, n < 3 ? 120 : 400));
  }
  await load(id, signal);
  keep.set('last', id);
  frame ??= build();
  if (!frame.el.isConnected) fill(app, frame.el);
  frame.side.load();
}

let timer = 0;

/** 見えている間だけ、番号を聞く。変わっていたら取り込む。サーバーが止まっていても、いまの画面は消さずに、聞き直し続ける。 */
async function look() {
  clearTimeout(timer);
  if (document.hidden) return;
  try {
    if (frame && wiki.id) {
      const state = await ask('state');
      frame.state = state;
      trouble = null;
      if (state.step === 'ready' && state.version !== wiki.version && (chosen('fresh') !== 'off' || waited.size)) await renew();
    }
  } catch (error) {
    if (['locked', 'stopped'].includes(error.kind)) trouble = error;
  }
  notices();
  timer = setTimeout(look, trouble ? AGAIN : LOOK);
}

/** 木・件数・つながりは、すぐに直す。読んでいる本文や一覧は、勝手には変えずに、知らせる。 */
async function renew() {
  const changed = await load();
  frame.side.load();
  frame.side.here(route.verb, route.name);
  if (shown.renew) shown.renew(changed);
  else for (const row of changed) waited.set(row.path, row);
}

/** 知らせのボタンを押したとき。 */
async function reflect() {
  if (frame.state.version !== wiki.version) await renew();
  waited = new Map();
  await again();
  notices();
}

// ---------------------------------------------------------------------------
// 外枠
// ---------------------------------------------------------------------------

function build() {
  const column = side();
  const main = h('main', { id: 'main', tabindex: -1 });
  const aside = h('aside', { class: 'aside', 'aria-label': 'このページのまわり' });
  const where = h('nav', { class: 'address', 'aria-label': '今いる所' });
  const alert = h('div', { class: 'notices', role: 'status' });
  const left = tool('side', '', () => narrow.matches ? drawer() : fold('side'));
  const right = tool('aside', '', () => fold('aside'));
  const bar = h('header', { class: 'bar' }, left, where,
    h('button', { type: 'button', class: 'ask', 'aria-haspopup': 'dialog', 'aria-label': 'ページを探す', 'aria-keyshortcuts': CTRL === '⌘' ? 'Meta+K' : 'Control+K', on: { click: () => openQuick() } }, icon('search'), h('span', null, 'ページを探す'), h('kbd', { 'aria-hidden': 'true' }, `${CTRL} K`)),
    tool('dial', '表示とキー', openPrefs), right);
  const work = h('div', { class: 'work' }, bar, alert, h('div', { class: 'desk' }, main, aside));
  const el = h('div', { class: 'frame' }, h('div', { class: 'side' }, tool('close', '左の柱を閉じる', () => (drawer(false), left.focus()), { class: 'tool shut' }), column.el), work);
  el.insertBefore(edge(el), work);
  el.addEventListener('click', event => {
    // 押した印は、開いた時点で別の印に替わっている。たどった道で見分ける
    if (el.classList.contains('side-open') && !event.composedPath().some(e => e === left || e.classList?.contains('side'))) drawer(false);
  });
  el.addEventListener('keydown', event => event.key === 'Escape' && el.classList.contains('side-open') && (drawer(false), left.focus()));
  frame = { el, main, aside, work, where, alert, side: column, left, right, state: null };
  for (const name of ['side', 'aside']) el.classList.toggle(`no-${name}`, keep.get(`no-${name}`, false));
  narrow.addEventListener('change', names);
  names();
  new ResizeObserver(settle).observe(work);
  return frame;
}

/** 柱をたたむ・出す。端末に覚える。 */
function fold(name) {
  keep.set(`no-${name}`, frame.el.classList.toggle(`no-${name}`));
  names();
  settle();
}

/** 狭い画面での、左の柱の引き出し。 */
function drawer(yes = !frame.el.classList.contains('side-open')) {
  if (!frame || yes === frame.el.classList.contains('side-open')) return;
  frame.el.classList.toggle('side-open', yes);
  names();
  if (yes) frame.el.querySelector('.side-in a').focus();
}

function names() {
  const { el, left, right, work } = frame;
  work.inert = narrow.matches && el.classList.contains('side-open');  // 引き出しの裏には、キーでも行けないようにする
  const open = narrow.matches ? el.classList.contains('side-open') : !el.classList.contains('no-side');
  retool(left, narrow.matches ? 'menu' : 'side', open ? '左の柱をたたむ' : '左の柱を出す');
  left.setAttribute('aria-expanded', open);
  retool(right, 'aside', el.classList.contains('no-aside') ? '右の柱を出す' : '右の柱をたたむ');
  right.setAttribute('aria-expanded', !el.classList.contains('no-aside'));
}

/** 右の柱を横に置けるかを決め、目次や絞り込みを、柱の先頭か、本文の前に移す。表は幅がほしいので、よほど広いときだけ。グラフは、選んだページの説明を見比べるものなので、早めに横に置く。 */
function settle() {
  if (!frame || !shown) return;
  const { guide, aside } = shown;
  const { el } = frame;
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  const wide = frame.work.clientWidth >= ({ list: 92, map: 60 }[route.verb] ?? 66) * rem;
  const can = wide && Boolean(aside || guide && !guide.el.hidden);
  const beside = can && !el.classList.contains('no-aside');
  el.classList.toggle('has-aside', Boolean(aside) || beside);
  el.classList.toggle('can-aside', can);
  el.classList.toggle('beside', beside);
  if (!guide || guide.beside === beside) return;
  guide.beside = beside;
  (beside ? frame.aside.firstChild : guide.slot).append(guide.el);
  guide.el.open = beside || Boolean(guide.open);
}
addEventListener('settle', settle);

const ABOVE = { type: ['types', '種類'], tag: ['tags', 'タグ'] };  // カテゴリの、全部を並べた画面

/** 上の帯の、いまの場所。どの段も押せる。 */
function address({ verb = '', name = '' }, made) {
  const parts = [];
  if (['page', 'folder', 'scope'].includes(verb) && name) {
    const steps = name.split('/');
    const last = verb === 'page' ? steps.length - 1 : steps.length;
    if (last && (wiki.many || last === 1)) parts.push(plate(steps[0]));
    parts.push(...steps.slice(1, last).map((s, i) => h('a', { href: to(`folder/${steps.slice(0, i + 2).join('/')}`) }, s)));
  }
  if (Object.hasOwn(ABOVE, verb)) parts.push(h('a', { href: to(ABOVE[verb][0]) }, ABOVE[verb][1]));
  if (verb && !(verb === 'scope' || verb === 'folder')) parts.push(h('span', { class: 'now', 'aria-current': 'page' }, bare(made.title)));
  fill(frame.where, parts.length ? h('ol', null, parts.map(p => h('li', null, p))) : null);
}

/** 画面の上に、消えるまで出しておく知らせ。 */
function notices() {
  if (!frame) return;
  const { state } = frame;
  const lines = [];
  const button = (text, act) => h('button', { type: 'button', on: { click: act } }, text);
  if (trouble) lines.push([`${trouble.message}。いま見えているのは、それまでの内容です。`, trouble.kind === 'stopped' ? `${DOOR}の「LLM Wiki」で開き直すと、続きが使えます。` : button('読み直す', () => location.reload())]);
  if (state?.failed) lines.push([state.failed]);
  if (state?.problem) lines.push([state.problem, 'いま見えているのは、この PC にある分です。']);
  if (wiki.heading) lines.push([wiki.heading]);
  if (site.moved) lines.push([`いつもの場所(127.0.0.1:${site.moved})を、ほかのアプリが使っているので、別の場所で開きました。しおりと表示の設定は、いつもの場所に戻ると、また出ます。`]);
  const quiet = [];
  if (waited.size) quiet.push([waited.size === 1 ? `「${bare([...waited.values()][0].title)}」が変わりました。` : `${number(waited.size)} ページが変わりました。`, button('反映する', reflect)]);
  else if (state?.version && state.version !== wiki.version && chosen('fresh') === 'off') quiet.push(['新しい変更があります。', button('反映する', reflect)]);
  const text = JSON.stringify([lines, quiet].map(all => all.map(l => l.map(x => typeof x === 'string' ? x : x.textContent))));
  if (frame.alert.dataset.text === text) return;
  frame.alert.dataset.text = text;
  const show = (l, name, sign) => h('p', { class: name }, icon(sign), h('span', null, l.map((x, i) => [i ? ' ' : null, x])));
  fill(frame.alert, lines.map(l => show(l, 'notice', 'caution')), quiet.map(l => show(l, 'notice quiet', 'again')));
}

// ---------------------------------------------------------------------------
// 近道
// ---------------------------------------------------------------------------

function shortcuts(event) {
  if (typing(event) || event.defaultPrevented || event.repeat) return;
  const ctrl = CTRL === '⌘' ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
  const key = event.key.toLowerCase();
  const obsidian = keep.get('obsidian', false);
  let act = null;
  if (ctrl && !event.altKey) {
    act = event.shiftKey ? { f: () => visit(to('search')) }[key] : { k: () => openQuick(), o: () => openQuick(), ...(obsidian ? { p: () => openQuick('>'), g: () => visit(to('map')) } : {}) }[key];
  } else if (!event.ctrlKey && !event.metaKey && !event.altKey && !editing(event.target) && !document.querySelector('dialog[open]') && singleKeys()) {
    act = { '/': () => openQuick(), '?': openPrefs }[event.key];
  }
  if (!act || !frame) return;
  event.preventDefault();
  act();
}

// 開いたままの画面に、新しい切符の付いた URL を貼ったとき。`#` から後ろが変わるだけでは、読み込みが起きない
// 開けなかった画面や、写している途中の画面から戻るとき。同じ文書の中の履歴なので、放っておくと URL だけが変わる
addEventListener('popstate', () => (!frame || strayed()) && location.reload());
addEventListener('hashchange', () => location.hash.startsWith('#ticket=') && location.reload());
addEventListener('error', event => event.error && say('画面の中で失敗しました。読み直すと直ることがあります'));

start();

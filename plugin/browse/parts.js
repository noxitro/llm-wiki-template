// どの画面でも使う部品: scope の札、状態の印、ページの行、内訳の棒、続きを足す一覧、空の画面。

import { ago, day, fill, h, icon, number, svg, titled, typing, when } from './dom.js';
import { unseen } from './mine.js';
import { kept, remember } from './nav.js';
import { pageUrl, site, tagName, term, to, wiki, zone } from './store.js';

// ---------------------------------------------------------------------------
// 札と印
// ---------------------------------------------------------------------------

/** 話題の色の点。色だけでは見分けられない組があるので、いつも名前と一緒に出す。 */
export const dot = folder => h('span', { class: `dot z${zone(folder)}` });

/** scope の札。 */
export const plate = (scope, link = true) => h(link ? 'a' : 'span', { class: `plate z${zone(scope)}`, href: link ? to(`scope/${scope}`) : null }, scope);

/** 表の枠。幅に収まる間は、ページと一緒に動かし、見出しは画面の上に留める。収まらないときだけ、枠の中で横に動かす。
 *  幅で中身を変える表は、fit を付ける。収まるかを測る前に呼ぶ(後だと、いったん枠に縮んで、見ていた所を失う)。 */
export function sheet(attrs, ...inside) {
  const el = h('div', { ...attrs, class: 'sheet-of' }, inside);
  el.refit = () => {
    const table = el.querySelector('table');
    if (table) el.classList.toggle('fits', table.offsetWidth <= el.clientWidth);
  };
  const watch = new ResizeObserver(() => {
    if (!el.isConnected) return watch.disconnect();
    el.fit?.();
    el.refit();
  });
  watch.observe(el);
  return el;
}

/** ページの置き場所の名前。scope が 1 つだけの wiki では、どのページにも同じ名前が付くだけなので、省く。 */
export const placed = row => [wiki.many ? row.scope : '', topic(row.folder)].filter(Boolean).join(' / ') || row.scope || '(ルート)';

/** 色の点と、置き場所の名前。link なら、それぞれの一覧へ行ける。 */
export function place(row, link = true) {
  const name = topic(row.folder);
  if (!row.scope) return h('span', { class: 'whereabouts' }, dot(row.folder), h('span', null, '(ルート)'));
  const steps = [wiki.many || !name ? [`scope/${row.scope}`, row.scope] : null, name ? [`folder/${row.folder}`, name] : null].filter(Boolean);
  return h('span', { class: 'whereabouts' }, dot(row.folder), h('span', null, joined(steps.map(([where, text]) => link ? h('a', { href: to(where) }, text) : text), ' / ')));
}

// 状態は、色より先に、塗り・点線・斜線の形で見分ける
const MARKS = {
  stable: () => [svg('circle', { cx: 8, cy: 8, r: 6.2, class: 'full' }), svg('path', { d: 'm5.2 8.2 2 2 3.7-4', class: 'cut' })],
  draft: () => [svg('circle', { cx: 8, cy: 8, r: 5.6, 'stroke-dasharray': '2.5 1.9' })],
  stale: () => [svg('path', { d: 'M8 2.2a5.8 5.8 0 0 0 0 11.6Z', class: 'full' }), svg('circle', { cx: 8, cy: 8, r: 5.8 })],
  unchecked: () => [svg('circle', { cx: 8, cy: 8, r: 5.8 }), svg('path', { d: 'M6.4 6.5a1.7 1.7 0 1 1 2.3 1.6c-.5.2-.7.5-.7 1M8 11.2v.01' })],
  away: () => [svg('circle', { cx: 8, cy: 8, r: 5.8 }), svg('path', { d: 'M5.3 8v.01M8 8v.01M10.7 8v.01' })],
  deprecated: () => [svg('circle', { cx: 8, cy: 8, r: 5.8 }), svg('path', { d: 'm4 12 8-8' })],
};
export const mark = state => svg('svg', { viewBox: '0 0 16 16', class: `mark ${state}`, 'aria-hidden': 'true' }, ...(MARKS[state] ?? MARKS.unchecked)());

/** 状態がどういう意味か。初めての人にも通じる 1 文。 */
export const MEANS = {
  stable: '書いた後に、もう一度確かめた記録があります。前提にしてよいページですが、あなたの環境で確かめたとは限りません',
  draft: '書いた後にもう一度確かめた記録が、確定に要る人数の分、まだそろっていません。手がかりに使うページです',
  stale: '確かめてから時間がたちました。手がかりに使うページです',
  unchecked: 'だれが何を根拠に書いたかの記録が無いか、この wiki が知らない状態が書いてあります。正しいとみなさないでください',
  away: '本文を、まだこの PC に取り寄せられていません。信じてよいページかも、まだ分かりません',
  deprecated: '別のページにまとめられたか、使わないことになりました',
};
/** 使わないことにしたページか。状態は「廃止」と同じで、まとめた先が無い(本文は、前のまま残っている)。 */
export const unwanted = row => row.state === 'deprecated' && !row.next;
/** 状態の呼び名。 */
export const called = row => unwanted(row) ? '使わない' : site.states[row.state] ?? row.state;
export const state = row => h('span', { class: `state ${row.state}`, title: unwanted(row) ? '使わないことにしたページです。本文は、前のまま残っています' : MEANS[row.state] }, mark(row.state), called(row));

/** 使わないことにした、人・日・理由。 */
export const ending = ({ at, user, why }, head) => [head, user && at ? [person(user), ' が ', dated(at), ' に決めました。'] : null, why ? `理由: ${why.replace(/。$/, '')}。` : null];

/** 中身を取り寄せられなかったページの、本文の代わり。 */
export const away = () => h('p', { class: 'band' }, icon('caution'), h('span', null, '本文を取り寄せられませんでした。信じてよいページかも、まだ分かりません。つながると、もう一度取り寄せます。'));

export const typeName = name => Object.hasOwn(site.kinds, name) ? site.kinds[name] : name;
/** 種類の、英語の名前(ファイル・URL・検索に書くもの)と呼び名。種類を選ぶ所と説明する所で使う。何度も並ぶ行では、呼び名だけにして、触れたときに両方を出す。 */
export const typeBoth = name => Object.hasOwn(site.kinds, name) ? `${name}(${site.kinds[name]})` : name;
export const type = row => row.type ? h('span', { title: typeBoth(row.type) }, typeName(row.type)) : null;
export const SURE = { '◎': 'じかに確かめた', '○': '間接の裏付けがある' };

/** 困っていることだけを、短い札で。ふつうのページには何も出ない。 */
export function troubles(row) {
  return ['contradiction', 'unreviewed', 'broken', 'unreadable', 'pending'].filter(name => row.has.includes(name)).map(name => h('span', { class: `trouble ${name}`, title: site.flags[name] }, name === 'pending' ? null : icon('caution'), site.signs[name]));
}

/** 状態と印のどれかのために、見直しが要るページか。どの画面でも、サーバーの付けたこの印で数える。 */
export const needsCare = row => row.has.includes('care');

// ---------------------------------------------------------------------------
// ページの行
// ---------------------------------------------------------------------------

/** ページへのリンク。data-path を付けておくと、触れたときに下見が出る。 */
export const pageLink = (path, text, at, params) => h('a', { href: pageUrl(path, at, params), data: { path } }, text ?? (wiki.by.has(path) ? titled(wiki.by.get(path).title) : path));

export const topic = folder => folder.split('/').slice(1).join(' / ');
export const news = row => unseen(row) ? h('span', { class: 'fresh', title: 'まだ見ていない変更があります' }) : null;
const odd = row => row.state === 'stable' ? null : h('span', { class: 'odd', title: called(row) }, mark(row.state), h('span', { class: 'unseen' }, called(row)));

/** 一覧の 1 行。題名・説明・話題と状態。title と about に、印を付けたものを渡せる。about が false なら説明を、kind が false なら種類を出さない。 */
export function pageRow(row, { title, params, extra, about = titled(row.description), kind = true } = {}) {
  return h('article', { class: `row ${row.state}` },
    h('h3', null, news(row), pageLink(row.path, title, '', params)),
    about && row.description ? h('p', { class: 'about' }, about) : null,
    h('p', { class: 'facts' }, place(row, false), state(row), kind ? type(row) : null, troubles(row), when(row.updated)),
    extra);
}

/** 題名だけの短い行(柱や、つながりの欄)。困った状態のときだけ、印を付ける。 */
export const shortRow = (row, extra) => h('li', { class: row.state }, h('span', { class: `dot z${row.zone}`, title: placed(row) }), h('span', { class: 'short' }, news(row), pageLink(row.path), odd(row), extra));

/** 左の柱の木の 1 行。 */
export const leaf = (row, current) => h('li', null, h('a', { href: pageUrl(row.path), data: { path: row.path }, class: row.state, 'aria-current': row.path === current ? 'page' : null }, news(row), h('span', { class: 'leaf-name' }, titled(row.title)), odd(row)));

// ---------------------------------------------------------------------------
// 多い一覧
// ---------------------------------------------------------------------------

/** 多すぎる一覧は、始めの分だけを出し、残りはボタンで足す。足した件数は履歴に残すので、戻っても同じ所まで出ている。 */
export function paged(items, make, { name, first = 20, step = first, wrap = list => h('ul', { class: 'plain' }, list) } = {}) {
  let shown = Math.min(items.length, Math.max(first, kept().more?.[name] ?? 0));
  const list = wrap(items.slice(0, shown).map(make));
  if (items.length === shown) return list;
  const button = h('button', { type: 'button', class: 'more', on: { click: () => {
    const added = items.slice(shown, shown + step).map(make);
    list.append(...added);
    shown += added.length;
    remember({ more: { ...kept().more, [name]: shown } });
    label();
    added[0].querySelector('a, button')?.focus();
  } } });
  const label = () => {
    const left = items.length - shown;
    button.hidden = !left;
    button.textContent = left > step ? `次の ${number(step)} 件(${number(items.length)} 件中 ${number(shown)} 件)` : `残りの ${number(left)} 件`;
  };
  label();
  return h('div', null, list, button);
}

export const rows = list => h('div', { class: 'rows' }, list);

/** 打つ欄から ↓ で 1 件目へ、↑↓ で前後へ、Esc で欄へ戻る。target は、1 件に 1 つだけある、題名のリンク。開くのは、ふつうのリンクと同じ(Enter、Ctrl+Enter)。 */
export function walk(box, input, target = '.row h3 a') {
  const links = () => [...box.querySelectorAll(target)];
  const plain = event => !typing(event) && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey;
  const move = (event, at) => {
    const list = links();
    if (at >= 0 && !list.length) return;
    event.preventDefault();
    if (at < 0) input.focus();
    else list[Math.min(at, list.length - 1)].focus();
  };
  input.addEventListener('keydown', event => plain(event) && event.key === 'ArrowDown' && move(event, 0));
  box.addEventListener('keydown', event => {
    if (!plain(event) || event.target.matches('select, input')) return;
    if (event.key === 'Escape') return void move(event, -1);
    const at = links().indexOf(event.target);
    if (at >= 0 && event.key === 'ArrowDown') move(event, at + 1);
    else if (at >= 0 && event.key === 'ArrowUp') move(event, at - 1);
  });
}

// ---------------------------------------------------------------------------
// 数える・分ける
// ---------------------------------------------------------------------------

/** 値ごとの件数を、多い順に。of は、行から値(一覧でもよい)を取り出す。 */
export function tally(list, of) {
  const found = new Map();
  for (const row of list) for (const value of [of(row)].flat()) if (value) found.set(value, (found.get(value) ?? 0) + 1);
  return [...found].sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(b[0], 'ja'));
}

/** タグの内訳。数えるのは、押した先(`tag:`)と同じく、話題(フォルダ)の名前も入れて。並べるのは、タグとして使われている名前だけ(話題は、どの画面でも別に並ぶ)。 */
export function tagged(list) {
  const used = new Set(list.flatMap(r => r.tag.map(tagName)));
  return tally(list, r => r.labels).filter(([name]) => used.has(name));
}

export const newest = list => [...list].sort((a, b) => (b.updated > a.updated) - (b.updated < a.updated));
export const ORDER = ['stable', 'draft', 'stale', 'unchecked', 'away', 'deprecated'];

/** 状態の内訳。1 本の棒と、同じ数を書いた札。 */
export function stateBar(list, query = '') {
  const count = new Map(tally(list, r => r.state));
  const there = ORDER.filter(s => count.has(s));
  return h('div', { class: 'spread' },
    h('div', { class: 'spread-bar', 'aria-hidden': 'true' }, there.map(s => h('span', { class: s, style: { 'flex-grow': count.get(s) } }))),
    h('ul', { class: 'spread-key' }, there.map(s => h('li', null, h('a', { href: to('list', { q: `${query} ${term('state', site.states[s])}`.trim() }), title: MEANS[s] }, mark(s), site.states[s], h('b', null, number(count.get(s))))))));
}

/** 件数の棒。長さは、いちばん多いものとの比。 */
export const meter = (count, top) => h('span', { class: 'meter', 'aria-hidden': 'true' }, h('span', { style: { 'inline-size': `${Math.max(2, 100 * count / top)}%` } }));

/** 値ごとの件数の一覧。entries は [値, 件数, 呼び名(省くと値)]。 */
export function counts(entries, link, { name, first = 8 } = {}) {
  const top = Math.max(...entries.map(e => e[1]), 1);
  return paged(entries, ([value, count, called]) => h('li', null, h('a', { href: link(value) }, h('span', { class: 'name' }, called ?? value), meter(count, top), h('b', null, number(count)))), { name, first, step: 50, wrap: list => h('ul', { class: 'counts' }, list) });
}

/** 右の柱の 1 節。中身が無ければ、節ごと出さない。 */
export const part = (title, inside, count) => inside ? h('section', null, h('h2', null, title, count == null ? null : h('span', { class: 'count' }, number(count))), inside) : null;

// ---------------------------------------------------------------------------
// 空・待ち・失敗
// ---------------------------------------------------------------------------

export const empty = (title, ...rest) => h('div', { class: 'empty' }, h('p', { class: 'empty-title' }, title), rest.filter(Boolean).map(x => typeof x === 'string' ? h('p', null, x) : x));

/** 読み込んでいる間の骨組み。すぐに終わるときは見えない(CSS で、少し遅れて出す)。 */
export const waiting = (lines = 4) => h('div', { class: 'waiting', 'aria-hidden': 'true' }, Array.from({ length: lines }, () => h('span')));

export const failed = (error, again) => h('div', { class: 'empty failed', role: 'alert' }, h('p', { class: 'empty-title' }, icon('caution'), error.message), again ? h('button', { type: 'button', on: { click: again } }, 'もう一度') : null);

/** 後から届く中身の置き場。届くまでは骨組み、失敗したら理由と「もう一度」。 */
export function soon(get, show, signal, { lines = 4, tag = 'div', ...props } = {}) {
  const box = h(tag, props, waiting(lines));
  const run = async () => {
    try {
      fill(box, await show(await get(), box));
    } catch (error) {
      if (!signal?.aborted && error.name !== 'AbortError') fill(box, failed(error, run));
    }
  };
  box.done = run();
  return box;
}

// ---------------------------------------------------------------------------
// 文
// ---------------------------------------------------------------------------

/** 期限までの長さ(「あと 40 日」「12 日前に過ぎました」)。 */
export function until(value) {
  const days = Math.ceil((new Date(value) - new Date()) / 86400_000);
  if (Number.isNaN(days)) return '日時として読めない値';
  return days >= 0 ? `あと ${number(days)} 日` : `${ago(value)}に過ぎました`;
}

export const dated = value => h('time', { datetime: value, title: ago(value) }, day(value) || value);
export const person = name => h('a', { href: to(`person/${name}`) }, name);

/** 並びを「、」でつなぐ。 */
export const joined = (items, between = '、') => items.flatMap((x, i) => i ? [between, x] : [x]);


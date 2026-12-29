// 右の柱のつながり: まわりのグラフと、リンク元・リンク先・近い話題・リンクの無い言及。どれにも、つながる理由を付ける。

import { bare, fill, fold, h, number } from './dom.js';
import { neighbours } from './local.js';
import { inline, plain } from './markup.js';
import { failed, newest, paged, part, shortRow } from './parts.js';
import { near, pageUrl, unread, wiki } from './store.js';

const LEAST = 0.1;  // これより弱い「近い話題」は出さない
const FIRST = 5;

export function around(found, signal) {
  const local = h('div', null, neighbours(found.path, signal));
  const ties = h('div', { class: 'ties' }, linked(found));
  let now = found;
  const show = async () => {
    try {
      const got = await near(now.path);
      if (signal.aborted) return;
      fill(ties, linked(now, got));
      if (!got.ready) setTimeout(() => signal.aborted || show(), 2000);
    } catch (error) {
      if (!signal.aborted) fill(ties, linked(now), failed(error, show));
    }
  };
  return { el: [h('section', null, h('h2', null, 'まわりのグラフ'), local), ties], ready: show(), again: fresh => { now = fresh; fill(local, neighbours(now.path, signal)); show(); } };
}

const context = (path, l) => h('p', { class: 'context' }, l.heading ? h('a', { class: 'context-at', href: pageUrl(path, l.at) }, l.heading) : null, l.code ? h('code', null, plain(l.line)) : inline(l.line));
const why = text => h('p', { class: 'why' }, text);

function linked(found, got) {
  const page = path => wiki.by.get(path);
  const back = found.back.filter(b => page(b.path));
  const out = found.out.filter(o => page(o.path));
  const there = new Set([...back, ...out].map(r => r.path));
  const fresh = list => (list ?? []).filter(m => page(m.path) && !there.has(m.path) && there.add(m.path));
  const mentions = new Set([...got?.said ?? [], ...got?.says ?? []].map(m => m.path));  // 言及だけでつながるページは、下の節に、その行と一緒に出す
  const close = fresh(got?.rows.filter(r => r.weight >= LEAST && (!mentions.has(r.path) || r.why.some(w => because(w))))).map(r => [page(r.path), r.why.map(because).filter(Boolean)]).filter(([, reasons]) => reasons.length);
  const said = fresh(got?.said);
  const says = fresh(got?.says);
  const section = (title, name, rows, none) => rows.length || none ? part(title, rows.length ? listed(rows, name) : h('p', { class: 'soft' }, none), rows.length || null) : null;
  return [
    section('ここへのリンク', 'back', back.map(b => [page(b.path), [b.lines.map(l => context(b.path, l)), b.more ? why(`ほか ${number(b.more)} 行`) : null]]), unread() ? '本文を読めているページからは、リンクされていません。' : 'どのページからも、リンクされていません。'),
    section('ここからのリンク', 'out', out.map(o => [page(o.path), o.count > 1 ? h('span', { class: 'soft' }, ` ${o.count} か所`) : null])),
    section('近い話題', 'close', close.map(([r, reasons]) => [r, why(reasons.slice(0, 2).join('。'))])),
    section('リンクの無い言及', 'said', [...said.map(m => [page(m.path), [why(`このページの「${m.word}」が出てきます`), m.lines.map(l => context(m.path, l))]]), ...says.map(m => [page(m.path), why(`このページに「${m.word}」が出てきます`)])]),
  ];
}

function because([kind, strength, text]) {
  switch (kind) {
    case 'topic': return `同じ語が多い: ${text}`;
    case 'evidence': return `同じ根拠「${bare(text)}」を使っています`;
    case 'together': return '一緒に書き換えられたことがあります';
    case 'tag': return strength >= 0.05 ? `同じタグ: ${text}` : '';
    case 'from': return 'ここへまとめられたページ';
    case 'to': return 'まとめた先のページ';
    default: return '';
  }
}

const ORDERS = { '': ['出てきた順', rows => rows], updated: ['新しい順', rows => { const at = new Map(newest(rows.map(r => r[0])).map((r, i) => [r, i])); return [...rows].sort((a, b) => at.get(a[0]) - at.get(b[0])); }],
  title: ['題名順', rows => [...rows].sort((a, b) => a[0].title.localeCompare(b[0].title, 'ja'))], backlinks: ['よくリンクされる順', rows => [...rows].sort((a, b) => b[0].backlinks - a[0].backlinks)] };

/** 多いときだけ、並べ替えと絞り込みを付ける。rows は [ページ, 理由など]。 */
function listed(rows, name) {
  const box = h('div');
  const draw = (order = '', text = '') => {
    const wanted = fold(text.trim());
    const kept = ORDERS[order][1](rows.filter(([r]) => fold(`${r.title} ${r.path}`).includes(wanted)));
    fill(box, kept.length ? paged(kept, ([r, extra]) => shortRow(r, extra), { name, first: FIRST, step: 20 }) : h('p', { class: 'soft' }, '当たるページはありません。'));
  };
  draw();
  if (rows.length <= 8) return box;
  const order = h('select', { 'aria-label': '並べ替え', on: { change: () => draw(order.value, text.value) } }, Object.entries(ORDERS).map(([key, [called]]) => h('option', { value: key }, called)));
  const text = h('input', { type: 'search', 'aria-label': 'しぼる', placeholder: 'しぼる…', autocomplete: 'off', spellcheck: 'false', on: { input: () => draw(order.value, text.value) } });
  return [h('div', { class: 'tie-tools' }, text, order), box];
}

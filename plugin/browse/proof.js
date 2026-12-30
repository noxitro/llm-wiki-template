// 根拠: ページの下の一覧と、1 件だけの画面。根拠は、見たままの記録なので、飾らずに書かれたとおりに見せる。

import { ago, bare, copy, fill, h, icon, number, titled, when } from './dom.js';
import { light } from './lit.js';
import { blocks, recorded } from './markup.js';
import { failed, joined, pageLink, shortRow, waiting } from './parts.js';
import { evidence, pageUrl, Problem, unread, wiki } from './store.js';

const KINDS = { command: ['command', 'コマンドの出力'], file: ['file', 'ファイルの写し'], doc: ['doc', '文書の写し'] };
const kind = found => [icon(KINDS[found.kind]?.[0] ?? 'doc'), KINDS[found.kind]?.[1] ?? '根拠'];

/** 中身。lines は、見せる行の数。 */
export function evidenceBody(found, lines = Infinity) {
  if (!found.there) return h('p', null, '根拠のファイルが見つかりません。リンクが切れています。');
  if (!found.fetched) return h('p', null, '根拠を取り寄せられませんでした。つながるときに、もう一度開いてください。');
  if (found.purged) return h('p', null, '中身は、頼まれて消してあります。');
  return found.text ? recorded(found.text, lines) : blocks(found.blocks ?? []);
}

export const evidenceFacts = found => h('p', { class: 'facts' }, h('span', { class: 'kind' }, kind(found)), found.user ? h('span', null, `${found.user} の AI が記録`) : null, when(found.at));

const urls = got => got.urls?.map(u => h('p', { class: 'soft' }, h('a', { class: 'outside', link: u }, u, icon('out', '(外のサイト)'))));

/** 記録のファイルではない根拠の見せ方。wiki のページ、そのほかのファイル、外の URL、場所でない説明。記録のファイルなら null。 */
export const elsewhere = ({ path, page, file, outside: at }) => page ? ['この wiki のページ: ', pageLink(path)] : file ? ['この wiki のファイル(ここでは開けません): ', h('code', null, file)]
  : path ? null : [/^https?:\/\//i.test(at) ? h('a', { class: 'outside', link: at }, at, icon('out', '(外のサイト)')) : at || '場所が書いてありません'];

/** ページの下の一覧。中身は、開いた裏で 1 回にまとめて取り寄せておく。 */
export function proofs(found, signal) {
  if (!found.sources.length) return { el: h('section', { class: 'proofs' }, h('h2', { id: 'sources', tabindex: -1 }, '根拠'), h('p', null, 'このページには、根拠が 1 つも付いていません。')), ready: null, point() {}, show() {} };
  const all = [...found.sources].sort((a, b) => (a.n || 1e9) - (b.n || 1e9));
  const items = new Map(all.map(s => [s.id, item(s)]));
  const files = all.filter(s => !elsewhere(s));
  const ready = evidence(files.map(s => s.path)).then(got => got.forEach((g, i) => items.get(files[i].id).show(g)), error => signal.aborted || files.forEach(s => fill(items.get(s.id).inside, failed(error))));
  const link = p => h('a', { href: pageUrl(p), data: { path: p } }, p.split('/').at(-1));
  return {
    el: h('section', { class: 'proofs' }, h('h2', { id: 'sources', tabindex: -1 }, `根拠 ${number(all.length)} 件`), h('ol', null, [...items.values()].map(i => i.el)),
      found.unused.length ? h('p', { class: 'soft' }, 'まだ使っていない根拠: ', joined(found.unused.map(link))) : null,
      found.outside.length ? h('p', { class: 'soft' }, 'この wiki の外の根拠: ', joined(found.outside.map(o => h('a', { class: 'outside', link: o }, o, icon('out', '(外のサイト)'))))) : null),
    ready,
    /** 本文の番号に触れている間、一覧のどれかを示す。 */
    point: id => items.forEach((i, key) => i.el.classList.toggle('lit', key === id)),
    /** その根拠を開き、探した語の所まで動かす。 */
    async show(id, words) {
      const at = items.get(id);
      if (!at) return;
      at.el.firstChild.open = true;
      at.el.scrollIntoView({ block: 'start', behavior: 'instant' });
      await ready;
      if (signal.aborted) return;
      light(at.inside, words)[0]?.startContainer.parentElement.scrollIntoView({ block: 'center', behavior: 'instant' });
    },
  };
}

function item(s) {
  const facts = h('span', { class: 'proof-facts' });
  const inside = h('div', { class: 'proof-body' }, waiting(3));
  const el = h('li', null, h('details', null, h('summary', null, h('span', { class: 'proof-number' }, s.n || '–'), h('span', null, titled(s.title || s.outside || wiki.by.get(s.path)?.title || s.file || s.id)), facts), inside));
  const other = elsewhere(s);
  if (other) {
    fill(facts, s.used ? null : h('span', { class: 'trouble' }, '本文で使っていない'));
    fill(inside, h('p', null, other));
  }
  return { el, inside, show(got) {
    fill(facts, kind(got), got.at ? ` ${ago(got.at)}` : null, s.used ? null : h('span', { class: 'trouble' }, '本文で使っていない'), got.there ? null : h('span', { class: 'trouble' }, icon('caution'), '見つからない'));
    fill(inside, got.from ? h('p', { class: 'soft' }, got.from) : null, urls(got), evidenceBody(got, 60), h('p', { class: 'soft' }, h('a', { href: pageUrl(got.path) }, 'この根拠だけを開く'), got.pages.length > 1 ? `(ほか ${got.pages.length - 1} ページも使っています)` : null));
  } };
}

/** 根拠 1 件の画面。 */
export async function raw({ name }) {
  const path = `raw/${name}`;
  const [found] = await evidence([path]);
  if (!found.there) throw new Problem('', 'not_found');
  const users = found.pages.map(p => wiki.by.get(p)).filter(Boolean);
  return {
    title: bare(found.title || path),
    heading: titled(found.title || path),
    body: h('article', { class: 'page' }, evidenceFacts(found), h('p', { class: 'soft' }, '確かめたときの記録です。後から書き換えられることはありません。'), found.from ? h('p', null, `場所と版: ${found.from}`) : null, urls(found),
      found.text ? h('p', null, h('button', { type: 'button', class: 'small', on: { click: () => copy(found.text, '根拠をコピーしました') } }, icon('copy'), 'コピー')) : null, evidenceBody(found)),
    aside: h('section', null, h('h2', null, 'この根拠を使うページ', users.length || !unread() ? h('span', { class: 'count' }, number(users.length)) : null), users.length ? h('ul', { class: 'plain' }, users.map(r => shortRow(r))) : h('p', { class: 'soft' }, unread() ? '本文を読めているページでは、使われていません。' : '使っているページはありません。')),
  };
}

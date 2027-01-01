// 入口: 探す欄、話題の目次、最近見たページ、最近変わったページ。

import { bare, fill, h, icon, number } from './dom.js';
import { marks, recent, sawAll, unseen } from './mine.js';
import { overview } from './overview.js';
import { dot, empty, newest, paged, pageRow, plate, rows as rowsOf, shortRow, tagged, tally, typeBoth } from './parts.js';
import { alive, to, wiki } from './store.js';

/** ページが 1 つも無い wiki。探す・一覧・グラフなども、これになる。 */
export const bareWiki = async () => ({ title: wiki.id, heading: wiki.id, body: empty('この wiki には、まだページがありません', 'AI が作業の中で確かめた知見を書くと、ここに並びます。「いま分かったことを wiki に書いて」と頼むこともできます。') });

export async function home({ signal }) {
  const input = h('input', { type: 'search', name: 'q', 'aria-label': 'wiki を探す', placeholder: '症状やエラーの行', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'search' });
  const pages = alive(wiki.rows);
  const seen = recent(8);
  const kept = marks().slice(0, 8);
  return {
    title: wiki.id,
    hidden: true,
    body: h('div', { class: 'home' },
      h('form', { class: 'find big', role: 'search', action: to('search') }, icon('search'), input, h('button', { type: 'submit' }, '探す')),
      h('div', { class: 'home-top' },
        h('section', { class: 'directory' }, h('h2', null, '話題'), directory()),
        h('section', { class: 'overview' }, h('h2', null, 'グラフ'), overview(signal)),
        latest(),
        h('section', { class: 'cuts' }, h('h2', null, 'ほかの分け方'), h('dl', null,
          cut('種類', tally(pages, r => r.type), v => to(`type/${v}`), typeBoth, h('a', { href: to('types') }, '種類の説明')),
          cut('タグ', tagged(pages).slice(0, 16), v => to(`tag/${v}`), v => v, h('a', { href: to('tags') }, 'タグの全部')),
          cut('書いた人', tally(pages, r => r.user).slice(0, 16), v => to(`person/${v}`)))),
        seen.length || kept.length ? h('div', { class: 'home-two' },
          seen.length ? h('section', null, h('h2', null, '最近見たページ'), h('ul', { class: 'plain' }, seen.map(r => shortRow(r)))) : null,
          kept.length ? h('section', null, h('h2', null, 'しおり'), h('ul', { class: 'plain marks' }, kept.map(m => h('li', null, icon('mark'), h('a', { href: m.url }, m.title))))) : null) : null)),
    focus: input,
  };
}

/** 話題の一覧。scope が 2 つ以上あれば、scope ごとに分ける。下の「最近変わったページ」が、開いてすぐ見えるように、説明は scope のページに任せる。 */
const directory = () => paged(wiki.scopes, scope, { name: 'scopes', first: 8, step: 40, wrap: list => h('div', null, list) });

/** scope 1 つ分。話題は、件数の多い順。 */
function scope({ name, description }) {
  const pages = alive(wiki.rows).filter(r => r.scope === name);
  const loose = pages.filter(r => r.folder === name).length;  // 話題のフォルダに入っていないページ
  const topics = tally(pages.filter(r => r.folder !== name), r => r.folder.split('/')[1]);
  return h('div', { class: 'ward' }, wiki.many ? h('h3', { title: description ? bare(description) : null }, plate(name)) : null, h('div', null,
    topics.length ? paged(topics, ([t, n]) => wiki.many ? h('li', null, h('a', { href: to(`folder/${name}/${t}`) }, t), h('span', { class: 'count' }, number(n))) : h('li', null, h('a', { href: to(`folder/${name}/${t}`) }, dot(`${name}/${t}`), h('span', { class: 'name' }, t), h('span', { class: 'count' }, number(n)))),
      { name: `topics-${name}`, first: wiki.many ? 8 : 18, step: 60, wrap: list => h('ul', { class: wiki.many ? 'topics' : 'subjects' }, list) }) : null,
    loose ? h('p', { class: 'topics' }, h('a', { href: to(`scope/${name}`) }, topics.length ? 'そのほか' : 'ページの一覧'), h('span', { class: 'count' }, number(loose))) : topics.length ? null : h('p', { class: 'soft' }, 'まだページがありません。')));
}

function latest() {
  const box = h('section', { class: 'latest' });
  const draw = () => {
    const fresh = wiki.rows.filter(unseen).length;
    fill(box, h('div', { class: 'head-row' }, h('h2', null, '最近変わったページ', fresh ? h('span', { class: 'count new' }, `新着 ${number(fresh)}`) : null),
      fresh ? h('button', { type: 'button', class: 'small', on: { click: () => { sawAll(); draw(); } } }, '全部見たことにする') : null, h('a', { href: to('changes') }, '変更の記録')),
    paged(newest(alive(wiki.rows)).slice(0, 100), r => pageRow(r), { name: 'latest', first: 8, step: 20, wrap: rowsOf }));
  };
  draw();
  return box;
}

const cut = (name, entries, link, called = v => v, more = null) => entries.length ? [h('dt', null, name), h('dd', null, h('ul', { class: 'topics' }, entries.map(([v, n]) => h('li', null, h('a', { href: link(v) }, called(v)), h('span', { class: 'count' }, number(n)))), more ? h('li', null, more) : null))] : null;

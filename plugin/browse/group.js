// カテゴリの画面: scope・話題(フォルダ)・種類・タグ・人。どれも同じ作りで、どんなページが入っていて、どんな様子かを見せる。

import { fill, h, icon, number, titled } from './dom.js';
import { changeList } from './changes.js';
import { mine } from './mine.js';
import { counts, dot, empty, joined, meter, needsCare, newest, ORDER, paged, pageRow, part, plate, rows as rowsOf, sheet, shortRow, soon, stateBar, tagged, tally, topic, typeBoth } from './parts.js';
import { markButton } from './query.js';
import { alive, ask, Problem, site, tagName, term, to, unread, wiki } from './store.js';

const KINDS = {
  scope: { of: r => r.scope, name: v => v, field: 'scope', label: 'scope' },
  folder: { of: null, name: v => v.split('/').at(-1), field: 'path', label: '話題' },
  type: { of: r => r.type, name: typeBoth, field: 'type', label: '種類' },
  tag: { of: r => r.labels, name: v => v, field: 'tag', label: 'タグ' },
  person: { of: r => r.user, name: v => v, field: 'user', label: '人' },
};
const collator = new Intl.Collator('ja', { numeric: true });
const ORDERS = { updated: ['新しい順', newest], backlinks: ['よくリンクされる順', rows => [...rows].sort((a, b) => b.backlinks - a.backlinks)], title: ['題名順', rows => [...rows].sort((a, b) => collator.compare(a.title, b.title))],
  state: ['状態の順', rows => [...rows].sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state))] };

export async function group({ verb, name, signal }) {
  const kind = KINDS[verb];
  const all = wiki.rows.filter(verb === 'folder' ? r => r.folder === name || r.folder.startsWith(`${name}/`) : r => [kind.of(r)].flat().includes(verb === 'tag' ? tagName(name) : name));
  const inside = alive(all);
  if (verb === 'person') return person(name, inside, signal);
  const unsure = ['type', 'tag'].includes(verb) && unread();  // 種類とタグは本文に書いてあるので、取り寄せられていないページがある間は、「無い」と言い切れない
  const known = verb === 'scope' ? wiki.scopes.some(s => s.name === name) : verb === 'type' && Object.hasOwn(wiki.types, name) && !unsure;
  if (!all.length && !known) throw new Problem('', 'not_found');
  const query = term(kind.field, verb === 'folder' ? `${name}/` : name);
  const note = verb === 'scope' ? wiki.scopes.find(s => s.name === name)?.description : verb === 'type' ? wiki.types[name]?.about : '';
  const popular = [...inside].sort((a, b) => b.backlinks - a.backlinks).filter(r => r.backlinks).slice(0, 5);
  const care = inside.filter(needsCare).length;
  const old = all.length - inside.length;
  const deeper = verb === 'scope' || verb === 'folder' ? tally(inside, r => r.folder === name ? null : r.folder.slice(name.length + 1).split('/')[0]) : [];
  // ほかの話題に置いてあって、この話題と同じ名前のタグが付いたページ
  const word = kind.name(name);
  const beside = verb === 'folder' ? alive(wiki.rows).filter(r => !inside.includes(r) && r.labels.includes(tagName(word))) : [];
  const mark = markButton(() => [to(`${verb}/${name}`), `${kind.label}: ${kind.name(name)}`]);
  mark.show();
  const inList = (field, v) => to('list', { q: `${query} ${term(field, v)}` });
  return {
    title: kind.name(name),
    heading: verb === 'scope' ? plate(name, false) : [kind.name(name), h('span', { class: 'kind-of' }, kind.label)],
    body: h('div', { class: 'group' },
      note ? h('p', { class: 'lead' }, titled(note)) : null,
      h('p', { class: 'group-links' }, h('a', { class: 'button small', href: to('search', { q: query }) }, icon('search'), 'この中を探す'), h('a', { class: 'button small', href: to('list', { q: query }) }, icon('list'), '一覧'), h('a', { class: 'button small', href: to('map', { q: query }) }, icon('map'), 'グラフ'), mark),
      deeper.length ? h('section', null, h('h2', null, '話題'), h('ul', { class: 'topics' }, deeper.map(([v, n]) => h('li', null, h('a', { href: to(`folder/${name}/${v}`) }, v), h('span', { class: 'count' }, number(n)))))) : null,
      inside.length ? pageList(inside, 'pages', 'ページ', { kind: verb !== 'type' }) : unsure ? empty('いま使われているページがあるかは、まだ分かりません', `本文を取り寄せられていないページが ${number(unsure)} あります。つながると、もう一度取り寄せます。`) : empty(all.length ? 'いま使われているページは、ありません' : 'まだページがありません', all.length ? null : `この${verb === 'type' ? '種類のページ' : ' scope の話'}を AI が書くと、ここに並びます。`),
      beside.length ? pageList(beside, 'beside', `ほかの話題にある「${word}」のページ`) : null),
    aside: [
      all.length ? part('状態', [inside.length ? stateBar(inside, query) : null, care ? h('p', null, h('a', { href: to('list', { q: `${query} ${term('has', site.signs.care)}` }) }, `見直しが要る ${number(care)} ページ`)) : null, old ? h('p', null, h('a', { href: to('list', { q: `${query} ${term('state', site.states.deprecated)}` }) }, `廃止と「使わない」の ${number(old)} ページ`)) : null]) : null,
      popular.length ? part('よくリンクされるページ', h('ul', { class: 'plain' }, popular.map(r => shortRow(r, h('span', { class: 'soft' }, ` ${number(r.backlinks)} か所から`))))) : null,
      verb === 'type' ? null : several('種類', tally(inside, r => r.type).map(([v, n]) => [v, n, typeBoth(v)]), v => inList('type', v)),
      several('タグ', tagged(inside).filter(([v]) => verb === 'tag' || verb === 'folder' ? v !== tagName(word) : true), v => inList('tag', v)),
      verb === 'scope' || verb === 'folder' ? null : !wiki.many ? several('話題', tally(inside, r => r.folder === r.scope ? '' : r.folder).map(([v, n]) => [v, n, topic(v)]), v => inList('path', `${v}/`)) : several('scope', tally(inside, r => r.scope), v => inList('scope', v)),
      several('書いた人', tally(inside, r => r.user), v => inList('user', v)),
      ties(inside, verb === 'scope' ? r => r.scope : r => r.folder, verb === 'scope' ? 'リンクでつながる scope' : 'リンクでつながる話題', verb === 'scope' ? 'scope' : 'folder'),
    ],
  };
}

/** フォルダの名前。scope が 1 つだけなら、話題だけ。 */
const called = folder => wiki.many ? folder.replaceAll('/', ' / ') : topic(folder) || folder;
const several = (title, entries, link) => entries.length ? part(title, counts(entries, link, { name: title })) : null;

/** 並べ替えの付いた、ページの一覧。look は、行の見せ方(pageRow に渡すもの)。 */
function pageList(rows, name, title = 'ページ', look = {}) {
  const box = h('div');
  const draw = order => fill(box, paged(ORDERS[order][1](rows), r => pageRow(r, look), { name, first: 20, step: 40, wrap: rowsOf }));
  const order = h('select', { 'aria-label': `${title}の並べ替え`, on: { change: () => draw(order.value) } }, Object.entries(ORDERS).map(([key, [called]]) => h('option', { value: key }, called)));
  draw('updated');
  return h('section', null, h('div', { class: 'head-row' }, h('h2', null, title, h('span', { class: 'count' }, number(rows.length))), rows.length > 5 ? order : null), box);
}

/** このカテゴリの外の、どことリンクしているか。 */
function ties(inside, of, title, verb) {
  const mine = new Set(inside);
  const own = new Set(inside.map(of));
  const there = new Map();
  for (const r of inside) {
    for (const [way, others] of [['out', r.out], ['in', r.in]]) for (const o of others) {
      if (mine.has(o) || own.has(of(o)) || !of(o)) continue;
      const found = there.get(of(o)) ?? { out: 0, in: 0 };
      found[way] += 1;
      there.set(of(o), found);
    }
  }
  const all = [...there].sort((a, b) => b[1].out + b[1].in - a[1].out - a[1].in);
  return all.length ? part(title, paged(all, ([v, n]) => h('li', null, dot(v), h('span', { class: 'short' }, h('a', { href: to(`${verb}/${v}`) }, called(v)), h('span', { class: 'soft' }, [n.out ? ` ここから ${n.out}` : null, n.in ? ` ここへ ${n.in}` : null]))), { name: 'ties', first: 6 })) : null;
}

/** 人の画面。その人の AI が書いたページと、確かめたページ。 */
async function person(name, wrote, signal) {
  const checked = alive(wiki.rows).filter(r => r.verified.includes(name));
  if (!wrote.length && !checked.length) throw new Problem('', 'not_found');
  const past = soon(() => ask('changes', { limit: 500 }, signal), all => {
    const mine = all.filter(c => c.user === name).slice(0, 20);
    return mine.length ? [h('h2', null, '最近したこと'), changeList(mine)] : null;
  }, signal, { class: 'history', tag: 'section' });
  return {
    title: name,
    heading: [name, h('span', { class: 'kind-of' }, '人')],
    body: h('div', { class: 'group' }, h('p', { class: 'lead' }, `${name} の AI が書いたページと、確かめたページです。`),
      h('p', { class: 'group-links' }, h('a', { class: 'button small', href: to('list', { q: term('user', name) }) }, icon('list'), '書いたページの一覧'), h('a', { class: 'button small', href: to('map', { q: term('user', name) }) }, icon('map'), 'グラフ')),
      wrote.length ? pageList(wrote, 'wrote', '書いたページ', { about: false }) : null,
      checked.length ? pageList(checked, 'checked', '確かめたページ', { about: false }) : null, past),
    aside: [wrote.length ? part('書いたページの状態', stateBar(wrote, term('user', name))) : null, several('よく書く話題', tally(wrote, r => r.folder).map(([v, n]) => [v, n, called(v)]), v => to(`folder/${v}`)), several('よく使うタグ', tagged(wrote), v => to(`tag/${v}`))],
  };
}

// ---------------------------------------------------------------------------
// 種類
// ---------------------------------------------------------------------------

/** 並べるのは、決まりに書いてある順(AI が選ぶときに見る順)。まだページの無い種類も出す。 */
export async function types() {
  const rows = alive(wiki.rows);
  const inside = name => rows.filter(r => r.type === name);
  const names = [...new Set([...Object.keys(wiki.types), ...tally(rows, r => r.type).map(([name]) => name)])];
  const top = Math.max(...names.map(name => inside(name).length), 1);
  const line = name => {
    const here = inside(name);
    const { about = 'この wiki の決まりには無い種類です。', headings = [] } = wiki.types[name] ?? {};
    return h('article', { class: 'row' }, h('h2', null, h('a', { href: to(`type/${name}`) }, typeBoth(name))),
      h('p', { class: 'about' }, titled(about)),
      headings.length ? h('p', { class: 'facts' }, `必ず書く見出し: ${headings.join('・')}`) : null,
      h('div', { class: 'meter-cell' }, here.length ? [h('span', null, meter(here.length, top), h('span', null, h('b', null, number(here.length)), ' ページ')), `確定 ${Math.round(100 * here.filter(r => r.state === 'stable').length / here.length)}%`] : unread() ? 'まだ分かりません' : 'まだありません'));
  };
  return {
    title: '種類',
    body: h('div', { class: 'kinds' },
      h('p', { class: 'soft' }, 'どのページにも、AI が種類を 1 つ付けます。上から順に見て、最初に当てはまるものです。'),
      unread() ? h('p', { class: 'soft' }, `本文を取り寄せられていない ${number(unread())} ページの種類は、まだ分かりません。`) : null,
      rowsOf(names.map(line))),
  };
}

// ---------------------------------------------------------------------------
// タグ
// ---------------------------------------------------------------------------

export async function tags() {
  const inside = new Map();
  for (const r of alive(wiki.rows)) for (const t of r.labels) inside.set(t, [...(inside.get(t) ?? []), r]);
  if (!inside.size) return { title: 'タグ', body: unread() ? empty('タグは、まだ分かりません', '本文を取り寄せられていません。つながると、もう一度取り寄せます。') : empty('タグの付いたページは、まだありません') };
  const none = alive(wiki.rows).filter(r => !r.tag.length && r.state !== 'away');
  const all = [...inside].sort((a, b) => b[1].length - a[1].length || collator.compare(a[0], b[0]));
  const top = all[0][1].length;
  const SORTS = { count: ['多い順', () => all], name: ['名前順', () => all.toSorted((a, b) => collator.compare(a[0], b[0]))], fresh: ['最近使われた順', () => all.map(e => [e, newest(e[1])[0].updated]).sort((a, b) => (b[1] > a[1]) - (b[1] < a[1])).map(([e]) => e)] };
  const line = ([tag, rows]) => h('tr', null, h('th', { scope: 'row' }, h('a', { href: to(`tag/${tag}`) }, tag)),
    h('td', { class: 'meter-cell' }, h('span', null, meter(rows.length, top), h('b', null, number(rows.length)))),
    h('td', { class: 'to-r' }, `${Math.round(100 * rows.filter(r => r.state === 'stable').length / rows.length)}%`),
    h('td', { class: 'with' }, tally(rows, r => r.labels.filter(t => t !== tag)).slice(0, 4).map(([t]) => [h('a', { class: 'tag', href: to('list', { q: `${term('tag', tag)} ${term('tag', t)}` }) }, t), ' '])),
    h('td', { class: 'used' }, wiki.many ? tally(rows, r => r.scope).map(([s]) => [plate(s), ' ']) : joined(tally(rows, r => r.folder === r.scope ? '' : r.folder).slice(0, 4).map(([f]) => h('a', { class: 'whereabouts', href: to(`folder/${f}`) }, dot(f), topic(f))), ' ')));
  const odd = likely([...inside.keys()]);
  const box = h('div');
  const draw = by => fill(box, paged(SORTS[by][1](), line, { name: 'tags', first: 100, step: 200, wrap: list => {
    const body = h('tbody', null, list);
    const table = sheet({}, h('table', { class: 'tags' }, h('thead', null, h('tr', null, [['タグ'], ['ページ'], ['確定', 'to-r'], ['よく一緒に付くタグ', 'with'], [wiki.many ? '使う scope' : '使う話題', 'used']].map(([t, css]) => h('th', { scope: 'col', class: css }, t)))), body));
    table.append = (...more) => body.append(...more);
    return table;
  } }));
  const order = h('select', { 'aria-label': 'タグの並べ替え', on: { change: () => {
    mine.set('tags', order.value);
    draw(order.value);
  } } }, Object.entries(SORTS).map(([key, [called]]) => h('option', { value: key, selected: key === mine.get('tags', 'count') }, called)));
  draw(order.value);
  return {
    title: 'タグ',
    body: [h('div', { class: 'head-row' }, h('p', { class: 'soft' }, `${number(all.length)} 個のタグがあります。話題(フォルダ)の名前も、タグとして数えています。`), order), box],
    aside: [odd.length ? part('書き方のゆれかもしれないタグ', h('ul', { class: 'plain' }, odd.map(pair => h('li', null, h('span', { class: 'short' }, pair.flatMap((t, i) => [i ? ' と ' : null, h('a', { href: to(`tag/${t}`) }, t)])))))) : null,
      none.length ? part('タグの無いページ', paged(none, r => shortRow(r), { name: 'untagged', first: 10 }), none.length) : null],
  };
}

/** つなぎ方や、複数形の s だけが違うタグの組。 */
function likely(names) {
  const same = new Map();
  for (const name of names) {
    const base = name.toLowerCase().replace(/[-_. ]/g, '').replace(/(?<=\w{3})s$/, '');
    same.set(base, [...(same.get(base) ?? []), name]);
  }
  return [...same.values()].filter(all => all.length > 1);
}

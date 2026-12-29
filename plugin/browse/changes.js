// 変更の記録と、差分。

import { bare, day, fill, h, icon, number, when } from './dom.js';
import { kept, remember } from './nav.js';
import { empty, failed, paged, pageLink, person, soon } from './parts.js';
import { ask, pageUrl, to, wiki } from './store.js';

const HOW = { A: ['plus', '書いた'], M: ['again', '変えた'], D: ['close', '消した'] };
const last = path => path.split('/').at(-1);
/** 変更の名前。場所で書いてある所は、いまもあるページなら、題名にする。 */
const called = change => change.title.replace(/^wiki: /, '').split(/(?<= )|(?= )/).map(word => wiki.by.has(word) ? `「${bare(wiki.by.get(word).title)}」` : word).join('').replaceAll('」 ', '」');

/** 審査の結果。確かめた記録を足しても、確定に変わらなければ、審査は要らない。unread は、1 ページの記録で、ほかのページの直しと一緒に、文章を変えずに触れただけか。 */
const review = (value, unread) => unread ? h('span', null, '文章は変えていないので、文章の審査はしていません') : value.startsWith('verify-pass') ? h('span', { title: value.slice(12) }, '確かめた記録が、別の AI の審査を通りました') : value.startsWith('pass') ? h('span', { title: value.slice(5) }, '別の AI の審査を通りました') : value === 'none' ? h('span', { class: 'trouble' }, icon('caution'), '審査なし') : null;

/** 日ごとに分けて並べる。path を渡すと、そのページの分だけを見せる。open は、いちばん新しい差分を開いておくか。 */
export function changeList(found, { path = '', open = false } = {}) {
  const days = Map.groupBy(found, c => day(c.at));
  return [...days].map(([at, list], i) => h('section', { class: 'day' }, h('h2', null, h('time', { datetime: at }, at), h('span', { class: 'soft' }, when(at))), h('ol', { class: 'changes' }, list.map((c, j) => entry(c, path, open && !i && !j)))));
}

function entry(change, path, open) {
  const files = change.files.filter(f => !f.evidence && (!path || f.path === path || change.files.length === 1 || !wiki.by.has(f.path)));
  const proofs = change.files.filter(f => f.evidence);
  return h('li', { class: 'change' },
    h('h3', null, h('a', { href: to('changes', { at: change.commit }) }, called(change))),
    h('p', { class: 'facts' }, change.user ? h('span', null, person(change.user), ` の AI${change.by ? `(${change.by})` : ''}`) : null, h('time', { datetime: change.at }, new Date(change.at).toLocaleTimeString('ja-JP', { hour: '2-digit', minute: '2-digit' })), review(change.review, Boolean(path) && files.length > 0 && files.every(f => f.unread)), change.pending ? h('span', { class: 'trouble pending' }, '未公開') : null),
    change.files.length ? null : h('p', { class: 'soft' }, change.home ? 'scope の一覧(wiki/index.md)が変わりました。' : '別々に入った変更を合わせただけで、ここで変わったページはありません。'),
    // まとめて入れた変更では、1 つに何千ページもある
    paged(files, f => file(f, Boolean(path), open, files.length === 1), { name: `files ${change.commit}`, first: 20, step: 100, wrap: list => h('div', null, list) }),
    proofs.length ? h('div', { class: 'soft proof-files' }, '根拠: ', paged(proofs, f => h('li', null, f.there ? h('a', { href: pageUrl(f.path), data: { path: f.path } }, last(f.path)) : last(f.path), f.how === 'D' ? '(消した)' : null), { name: `proofs ${change.commit}`, first: 12, step: 100 })) : null);
}

/** single は、1 ページの記録の中か。alone は、見出しの題名と同じページなので、題名をくり返さなくてよいか。 */
function file(f, single, open, alone) {
  const [sign, how] = HOW[f.how] ?? ['doc', '変えた'];
  const row = wiki.by.get(f.path);
  let asked = false;
  const box = h('details', { class: 'file', on: { toggle: () => {
    if (!box.open || asked) return;
    asked = true;
    box.append(soon(() => ask('diff', { old: f.old, new: f.new }), difference, null, { class: 'diff', lines: 3 }));
  } } }, h('summary', null, icon(sign), h('b', null, how), h('span', null, single || alone && row ? '変わった所' : row ? bare(row.title) : f.path)), single || !row ? null : h('p', { class: 'file-link' }, pageLink(f.path, 'このページを開く')));
  box.open = open;
  return box;
}

/** 行ごとの違い。色だけに頼らず、頭に + と − を付ける。 */
function difference(found) {
  if (found.missing) return empty('この版を取り寄せられませんでした', 'つながるときに、もう一度開いてください。');
  const fields = found.fields.map(f => h('tr', null, h('th', { scope: 'row' }, f.name), h('td', null, f.old ? h('del', null, f.old) : null, f.old && f.new ? ' → ' : null, f.new ? h('ins', null, f.new) : null)));
  const SIGN = { gone: ['−', '消した行'], new: ['+', '足した行'], same: ['', ''] };
  const line = l => l.how === 'skip' ? h('li', { class: 'skip' }, `変わっていない ${number(l.count)} 行`) : h('li', { class: l.how }, h('span', { class: 'sign' }, SIGN[l.how][0], h('span', { class: 'unseen' }, SIGN[l.how][1])), h('span', null, marked(l)));
  return [fields.length ? h('table', { class: 'fields' }, h('tbody', null, fields)) : null, found.lines.some(l => l.how === 'gone' || l.how === 'new') ? h('ol', { class: 'lines' }, found.lines.map(line)) : fields.length ? null : h('p', { class: 'soft' }, '本文は変わっていません。記録か日付だけが変わりました。')];
}

function marked({ text, marks }) {
  if (!marks?.length) return text || ' ';
  const out = [];
  let at = 0;
  for (const [from, end] of marks) {
    out.push(text.slice(at, from), h('mark', null, text.slice(from, end)));
    at = end;
  }
  return [...out, text.slice(at)];
}

// ---------------------------------------------------------------------------
// 全体の記録
// ---------------------------------------------------------------------------

const STEP = 100;

export async function changes({ params, signal }) {
  const path = params.get('path') ?? '';
  const at = params.get('at') ?? '';
  const all = h('p', null, h('a', { href: to('changes') }, '全部の記録を見る'));
  if (at) {
    const [found] = await ask('changes', { at }, signal);
    return found ? { title: called(found), body: [all, h('div', { class: 'history one' }, changeList([found], { open: true }))] } : { title: '変更が見つかりません', body: [empty('この変更は、いまの wiki の履歴にはありません'), all] };
  }
  let limit = Math.max(STEP, kept().more?.changes ?? 0);
  const box = h('div', { class: 'history' });
  const load = async () => {
    try {
      const found = await ask('changes', { path, limit }, signal);
      const seen = box.querySelectorAll('.change').length;
      fill(box, found.length ? changeList(found, { path }) : empty(path ? `「${path}」の変更の記録はありません` : 'まだ、だれも書いていません'),
        found.length === limit ? h('button', { type: 'button', class: 'more', on: { click: async () => {
          limit += STEP;
          remember({ more: { ...kept().more, changes: limit } });
          await load();
          box.querySelectorAll('.change h3 a')[seen || STEP]?.focus();
        } } }, `次の ${STEP} 件`) : null);
    } catch (error) {
      if (!signal.aborted) fill(box, failed(error, load));
    }
  };
  await load();
  return {
    title: path ? `${last(path)} の変更の記録` : '変更の記録',
    body: [path ? all : h('p', { class: 'soft' }, 'だれの AI が、いつ、何を書いたかの記録です。項目を開くと、変わった所が出ます。'), box],
  };
}

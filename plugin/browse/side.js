// 左の柱: wiki の名札、行き先、しおり、ページの木。

import { fill, fresh, h, icon, keep, later, number, tool, typing } from './dom.js';
import { marks, mine, toggleMark } from './mine.js';
import { go } from './nav.js';
import { dot, leaf, mark, needsCare, tally, typeBoth } from './parts.js';
import { alive, guess, site, to, unknown, wiki } from './store.js';

const PLACES = [['', 'home', '入口'], ['map', 'map', 'グラフ'], ['list', 'list', '一覧'], ['types', 'kind', '種類'], ['tags', 'tag', 'タグ'], ['care', 'care', '見直し'], ['changes', 'changes', '変更の記録'], ['help', 'help', 'ヘルプ']];
const collator = new Intl.Collator('ja', { numeric: true });

// 木の切り口。値は、行 → 入る枝(いくつでも)
const cutBy = () => Object.hasOwn(CUTS, mine.get('cut', 'place')) ? mine.get('cut', 'place') : 'place';
const CUTS = {
  place: ['場所', null],
  type: ['種類', row => row.type || unknown(row), typeBoth],
  state: ['状態', row => row.state, name => site.states[name]],
  tag: ['タグ', row => row.labels.length ? row.labels : [unknown(row) || '(タグなし)']],
  user: ['書いた人', row => row.user || unknown(row) || '(記録なし)'],
};

let tree, links, saved, current = '';

export function side() {
  links = h('nav', { 'aria-label': '行き先' });
  saved = h('nav', { class: 'saved', 'aria-label': 'しおり' });
  tree = h('div', { class: 'tree' });
  const filter = h('input', { type: 'search', placeholder: '題名でしぼる…', 'aria-label': 'ページの一覧を題名でしぼる', autocomplete: 'off', spellcheck: 'false', on: { input: later(event => grow(event.target.value), 120) } });
  const cut = h('select', { 'aria-label': 'ページの分け方', on: { change: event => {
    mine.set('cut', event.target.value);
    grow(filter.value);
  } } });
  addEventListener('marks', bookmarks);
  const el = h('div', { class: 'side-in' }, h('div', { class: 'name' }), links, saved, h('section', { 'aria-label': 'ページ' }, h('div', { class: 'side-head' }, h('h2', null, 'ページ'), cut, tool('up', '枝を全部閉じる', () => {
    mine.set('open', []);
    for (const button of tree.querySelectorAll('button[aria-expanded="true"]')) button.closest('li').open(false);
  })), h('label', { class: 'side-filter' }, icon('filter'), filter), tree));
  tree.addEventListener('keydown', keys);
  return {
    el,
    /** wiki を読み直したとき。 */
    load() {
      fill(el.firstChild, title());
      fill(cut, Object.entries(CUTS).map(([key, [name]]) => h('option', { value: key, selected: key === cutBy() }, name)));
      bookmarks();
      grow(filter.value);
    },
    here,
    /** 選びかけた wiki から、開く前に戻ってきたとき、選択欄も戻す。 */
    settle() {
      const pick = el.querySelector('.plaque select');
      if (pick) pick.value = wiki.id;
    },
  };
}

function title() {
  if (site.wikis.length < 2) return h('a', { href: to(), class: 'plaque' }, wiki.id);
  return h('label', { class: 'plaque' }, h('span', { class: 'unseen' }, '開く wiki'), h('select', { on: { change: event => go(`/${encodeURIComponent(event.target.value)}/`) } }, site.wikis.map(w => h('option', { value: w.id, selected: w.id === wiki.id }, w.id))), icon('down'));
}

/** 今いる所に印を付け、木をそこまで開く。 */
function here(verb, name) {
  current = verb === 'page' ? name : '';
  const care = wiki.rows.filter(needsCare).length;
  fill(links, h('ul', null, PLACES.map(([where, sign, text]) => h('li', null, h('a', { href: to(where), 'aria-current': verb === where ? 'page' : null }, icon(sign), h('span', null, text), where === 'care' && care ? h('span', { class: 'count' }, number(care), h('span', { class: 'unseen' }, ' ページ')) : null)))));
  for (const old of tree.querySelectorAll('[aria-current]')) old.removeAttribute('aria-current');
  if (current) reveal();
}

function bookmarks() {
  const list = marks();
  saved.hidden = !list.length;
  fill(saved, h('h2', null, 'しおり'), h('ul', null, list.map(m => h('li', null, h('a', { href: m.url }, icon('mark'), h('span', null, m.title)), tool('close', `しおり「${m.title}」を外す`, () => {
    toggleMark(m.url, m.title);
    (saved.querySelector('a') ?? links.querySelector('a')).focus();
  })))));
}

// ---------------------------------------------------------------------------
// 木
// ---------------------------------------------------------------------------

/** 枝 1 つ。中身は、初めて開いたときに作る(1 万ページでも、柱がすぐ出る)。 */
function branch(name, count, inside, { key, badge } = {}) {
  const id = fresh('branch');
  const list = h('ul', { id, hidden: true });
  let made = false;
  const open = yes => {
    if (yes && !made) {
      made = true;
      put(list, inside());
    }
    list.hidden = !yes;
    button.setAttribute('aria-expanded', yes);
  };
  const button = h('button', { type: 'button', 'aria-expanded': false, 'aria-controls': id, data: { key }, on: { click: () => {
    const yes = list.hidden;
    open(yes);
    const kept = new Set(mine.get('open', []));
    if (yes) kept.add(key);
    else kept.delete(key);
    mine.set('open', [...kept]);
  } } }, icon('right'), badge, h('span', { class: 'branch-name' }, name), h('span', { class: 'count' }, number(count)));
  const el = h('li', null, button, list);
  el.open = open;
  if (mine.get('open', []).includes(key)) open(true);
  return el;
}

const put = (el, items) => el.append(...items);

const leaves = rows => rows.sort((a, b) => collator.compare(a.title, b.title)).map(row => leaf(row, current));

function grow(text) {
  if (text.trim()) {
    const found = guess(text, 200).map(f => f.row);
    fill(tree, found.length ? h('ul', null, found.map(row => leaf(row, current))) : h('p', { class: 'nothing' }, `「${text.trim()}」に当たる題名はありません。`), h('a', { class: 'deeper', href: to('search', { q: text.trim() }) }, icon('search'), '本文まで探す'));
    return;
  }
  const cut = cutBy();
  fill(tree, h('ul', null, cut === 'place' ? byPlace() : byCut(cut)));
  if (current) reveal();
}

function byPlace() {
  const top = leaves(alive(wiki.rows).filter(r => !r.scope));  // どの scope にも入っていないページ
  // scope が 1 つだけなら、その枝は飛ばして、話題から始める
  if (!wiki.many) return wiki.scopes.flatMap(({ name }) => folders(alive(wiki.rows).filter(r => r.scope === name), name, true)).concat(top);
  return wiki.scopes.map(({ name: scope }) => {
    const rows = alive(wiki.rows).filter(r => r.scope === scope);
    return branch(scope, rows.length, () => folders(rows, scope), { key: scope, badge: dot(scope) });
  }).concat(top);
}

/** フォルダの中。下のフォルダを先に、ページを後に。 */
function folders(rows, folder, dots = false) {
  const below = tally(rows, r => r.folder === folder ? null : r.folder.slice(folder.length + 1).split('/')[0]).sort((a, b) => collator.compare(a[0], b[0]));
  return [...below.map(([name]) => {
    const path = `${folder}/${name}`;
    const inside = rows.filter(r => r.folder === path || r.folder.startsWith(`${path}/`));
    return branch(name, inside.length, () => folders(inside, path), { key: path, badge: dots ? dot(path) : null });
  }), ...leaves(rows.filter(r => r.folder === folder))];
}

function byCut(cut) {
  const [, of, name = value => value] = CUTS[cut];
  const all = cut === 'state' ? wiki.rows : alive(wiki.rows);  // 廃止は、案内か、使わないことにしたものなので、「状態」で分けたときにだけ出す
  return tally(all, of).map(([value, count]) => branch(name(value), count, () => leaves(all.filter(r => [of(r)].flat().includes(value))), { key: `${cut}:${value}`, badge: cut === 'state' ? mark(value) : null }));
}

/** 今のページまで枝を開き、柱の中だけを動かして、見える所に出す。 */
function reveal() {
  if (cutBy() === 'place') {
    const parts = current.split('/');
    for (let i = 1; i < parts.length; i += 1) tree.querySelector(`button[data-key="${CSS.escape(parts.slice(0, i).join('/'))}"]`)?.closest('li').open(true);
  }
  const el = tree.querySelector(`a[data-path="${CSS.escape(current)}"]`);
  if (!el) return;
  el.setAttribute('aria-current', 'page');
  const box = [tree, tree.closest('.side')].find(b => b && b.scrollHeight > b.clientHeight + 1);  // 背の低い画面では、柱ごと送る
  if (!box) return;
  const at = el.getBoundingClientRect();
  const around = box.getBoundingClientRect();
  if (at.top < around.top + 60 || at.bottom > around.bottom - 40) box.scrollTop += at.top - around.top - around.height / 2;
}

/** 矢印で上下に動き、右で開き、左で閉じる。Tab でも、全部にたどり着ける。 */
function keys(event) {
  if (typing(event) || event.ctrlKey || event.metaKey || event.altKey) return;
  const all = [...tree.querySelectorAll('button, a')].filter(el => el.checkVisibility());
  const at = all.indexOf(event.target);
  if (at < 0) return;
  const open = event.target.getAttribute('aria-expanded');
  const move = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: all.length - 1 }[event.key];
  if (move !== undefined) all[Math.max(0, Math.min(all.length - 1, move))].focus();
  else if (event.key === 'ArrowRight' && open === 'false') event.target.click();
  else if (event.key === 'ArrowRight' && open === 'true') all[at + 1]?.focus();
  else if (event.key === 'ArrowLeft' && open === 'true') event.target.click();
  else if (event.key === 'ArrowLeft') event.target.closest('ul')?.closest('li')?.querySelector('button')?.focus();
  else return;
  event.preventDefault();
}

// ---------------------------------------------------------------------------
// 柱の幅
// ---------------------------------------------------------------------------

const MIN = 200;
const MAX = 520;
const USUAL = 264;

/** 柱と本文の境。引くか、矢印の左右で、幅を変える。2 回押すと、もとの幅。幅は、字の大きさが「ふつう」のときの px で覚え、字の大きさに合わせて伸び縮みさせる。 */
export function edge(app) {
  const set = width => {
    const w = Math.round(Math.max(MIN, Math.min(MAX, width)));
    app.style.setProperty('--side', `${w / 16}rem`);
    el.setAttribute('aria-valuenow', w);
    keep.set('side', w);
  };
  const el = h('div', { class: 'edge', role: 'separator', tabindex: 0, 'aria-orientation': 'vertical', 'aria-label': '左の柱の幅', 'aria-valuemin': MIN, 'aria-valuemax': MAX, on: {
    keydown: event => {
      const by = { ArrowLeft: -16, ArrowRight: 16 }[event.key];
      if (!by) return;
      event.preventDefault();
      set(Number(el.getAttribute('aria-valuenow')) + by);
    },
    pointerdown: event => {
      el.setPointerCapture(event.pointerId);
      const move = e => set(e.clientX * 16 / parseFloat(getComputedStyle(document.documentElement).fontSize));
      el.addEventListener('pointermove', move);
      el.addEventListener('lostpointercapture', () => el.removeEventListener('pointermove', move), { once: true });
    },
    dblclick: () => set(USUAL),
  } });
  set(keep.get('side', USUAL));
  return el;
}


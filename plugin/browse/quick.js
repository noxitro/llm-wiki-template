// 素早い切り替え(Ctrl+K)。題名・探すための語・場所で当て、選んで開く。打っていないときは、最近見たページと、操作。`>` で始めると、操作だけ。

import { fill, fold, fresh, h, icon, number, titled, typing } from './dom.js';
import { lit } from './lit.js';
import { recent } from './mine.js';
import { go } from './nav.js';
import { called, mark, place, type } from './parts.js';
import { choose, chosen, openPrefs } from './prefs.js';
import { alive, guess, pageUrl, pasted, site, to, wiki } from './store.js';

const SHOWN = 12;
let box = null;

const anyPage = () => {
  const rows = alive(wiki.rows);
  return rows[Math.floor(Math.random() * rows.length)]?.path ?? '';
};
const dark = () => chosen('theme') ? chosen('theme') === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;

/** 操作。[絵, 名前, 行き先か働き, ほかの呼び名]。ほかの道具で覚えた名前でも探せる。 */
const acts = () => [
  ['home', '入口を開く', to(), 'ホーム home'],
  ['map', 'グラフを開く', to('map'), 'グラフビュー つながり graph view map 地図'],
  ['list', '一覧(表)を開く', to('list'), 'テーブル bases database'],
  ['kind', '種類を開く', to('types'), 'types カテゴリ category'],
  ['tag', 'タグを開く', to('tags'), 'tags'],
  ['care', '見直しを開く', to('care'), '手入れ 矛盾 期限 lint'],
  ['changes', '変更の記録を開く', to('changes'), '履歴 history'],
  ['help', 'ヘルプを開く', to('help'), '項目の意味 用語 パラメータ OKF frontmatter プロパティ properties help'],
  ['dice', '無作為に 1 ページ開く', () => go(pageUrl(anyPage())), 'ランダムなノート random'],
  [dark() ? 'sun' : 'moon', dark() ? '明るくする' : '暗くする', () => choose('theme', dark() ? 'light' : 'dark'), 'ダークモード ライトモード テーマ theme dark light'],
  ['dial', '表示とキーの設定', openPrefs, '設定 ホットキー settings hotkeys'],
  ...site.wikis.filter(w => w.id !== wiki.id).map(w => ['here', `${w.id} に切り替える`, `/${encodeURIComponent(w.id)}/`, 'vault 保管庫']),
];

/** 出す候補と、始めに選ぶもの。題名などにそのまま入っているページが無ければ、本文まで探す方を選ぶ。 */
function choices(text) {
  const able = (wanted, most) => acts().filter(([, name, , other]) => fold(`${name} ${other}`).includes(wanted)).slice(0, most).map(([sign, name, act]) => ({ sign, name, act }));
  if (text.startsWith('>')) return able(fold(text.slice(1).trim()), 40);
  if (!text) return [...recent(8).map(row => ({ row })), ...able('', 40)];
  const exact = pasted(text);
  const pages = exact ? [{ row: exact }] : guess(text, SHOWN);
  return [...pages, { sign: 'search', name: `「${text.length > 40 ? `${text.slice(0, 40)}…` : text}」を本文まで探す`, act: to('search', { q: text }) }, ...able(fold(text), 4)];
}

function line({ row, by, sign, name }, id, words) {
  return h('li', { role: 'option', id, 'aria-selected': false }, row
    ? [mark(row.state), h('span', { class: 'pick' }, titled(row.title, t => lit(t, words)), by ? h('span', { class: 'pick-by' }, '語: ', lit(by, words)) : null),
      h('span', { class: 'pick-more' }, place(row, false), type(row), row.state === 'stable' ? '' : ` ${called(row)}`)]
    : [icon(sign), h('span', { class: 'pick' }, name)]);
}

export function openQuick(start = '') {
  if (box) return box.querySelector('input').select();
  const name = fresh('quick');
  const input = h('input', { type: 'text', role: 'combobox', 'aria-label': 'ページを探す', 'aria-expanded': true, 'aria-controls': name, 'aria-autocomplete': 'list', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'go', autofocus: true, value: start, placeholder: '題名、エラーコード、場所… 操作は > で' });
  const list = h('ul', { role: 'listbox', id: name, 'aria-label': '見つかったもの' });
  const said = h('div', { class: 'said unseen', role: 'status' });
  box = h('dialog', { class: 'quick', 'aria-label': 'ページを探す', closedby: 'any' },
    h('div', { class: 'quick-ask' }, icon('search'), input), list,
    h('p', { class: 'quick-help', 'aria-hidden': 'true' }, h('span', null, h('kbd', null, '↑'), h('kbd', null, '↓'), ' 選ぶ'), h('span', null, h('kbd', null, 'Enter'), ' 開く'), h('span', null, h('kbd', null, 'Esc'), ' 閉じる')), said);
  let found = [];
  let at = -1;
  let last = null;
  let timer = 0;

  const pick = i => {
    list.children[at]?.setAttribute('aria-selected', 'false');
    at = i;
    const el = list.children[at];
    if (!el) return input.removeAttribute('aria-activedescendant');
    el.setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', el.id);
    el.scrollIntoView({ block: 'nearest' });
  };
  const update = quiet => {
    const text = input.value.trim();
    if (text === last) return;
    last = text;
    found = choices(text);
    const words = fold(text).split(/\s+/).filter(Boolean);
    fill(list, found.map((c, i) => line(c, `${name}-${i}`, words)));
    at = -1;
    pick(found.length ? 0 : -1);
    const pages = found.filter(c => c.row).length;
    clearTimeout(timer);  // 打つたびに読み上げると、追いつかない
    if (!quiet) timer = setTimeout(() => { said.textContent = pages ? `${number(pages)} ページ` : '題名に当たるページはありません。Enter で、本文まで探します'; }, 500);
  };
  const run = (choice, event) => {
    if (!choice) return;
    const url = choice.row ? pageUrl(choice.row.path) : typeof choice.act === 'string' ? choice.act : '';
    if (url && event && (event.ctrlKey || event.metaKey)) return void open(url, '_blank', 'noopener');
    box.close();
    if (url) go(url);
    else choice.act();
  };

  input.addEventListener('input', event => update(event.isComposing));
  input.addEventListener('compositionend', () => { last = null; update(false); });
  input.addEventListener('keydown', event => {
    if (typing(event)) return;
    const n = found.length;
    const move = { ArrowDown: () => (at + 1) % n, ArrowUp: () => (at - 1 + n) % n, PageDown: () => Math.min(n - 1, at + 8), PageUp: () => Math.max(0, at - 8) }[event.key];
    if (move && n) {
      event.preventDefault();
      pick(move());
    } else if (event.key === 'Enter') {
      event.preventDefault();
      run(found[at] ?? found[0], event);
    }
  });
  list.addEventListener('pointermove', event => {
    const i = [...list.children].indexOf(event.target.closest('li'));
    if (i >= 0 && i !== at) pick(i);
  });
  list.addEventListener('mousedown', event => event.preventDefault());  // 押しても、打つ所から離れない
  list.addEventListener('click', event => run(found[[...list.children].indexOf(event.target.closest('li'))], event));
  if (!('closedBy' in HTMLDialogElement.prototype)) box.addEventListener('click', event => event.target === box && box.close());
  box.addEventListener('close', () => {
    clearTimeout(timer);
    box.remove();
    box = null;
  });
  document.body.append(box);
  box.showModal();
  update(true);
  input.setSelectionRange(input.value.length, input.value.length);
}

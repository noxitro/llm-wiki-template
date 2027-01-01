// 条件の欄: 検索・一覧・グラフの、どれでも同じ書き方と、同じ動き。入口の欄からも、ここへ来る。

import { fill, h, icon, later, number, swap, typing } from './dom.js';
import { marked, onMarks, toggleMark } from './mine.js';
import { mark, ORDER, SURE, tagged, tally, topic, typeBoth } from './parts.js';
import { pasted, site, subject, term, to, wiki } from './store.js';

const VIEWS = [['search', 'search', '検索'], ['list', 'list', '一覧'], ['map', 'map', 'グラフ']];
const tidy = text => text.trim().replace(/\s+/g, ' ');

/**
 * verb はいまの画面。q と as は、いまの条件。change({ q, as }, push) は、条件が変わったとき。
 *
 * 打っている間は、いまの履歴を書き換える。Enter・札・絞り込みで条件が決まった後に、また打ち始めたら、戻れるように 1 つ積む。
 */
export function queryBar({ verb, q = '', as = '', label, hint, change, signal }) {
  let at = { q, as };
  let settled = Boolean(q);
  const input = h('input', { type: 'search', value: q, 'aria-label': label, placeholder: hint, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'search' });
  const told = h('p', { class: 'told-query', role: 'status' });
  const chips = h('ul', { class: 'chips', 'aria-label': 'いまの条件。押すと外れます' });
  const switcher = h('nav', { class: 'views', 'aria-label': '見せ方' });
  const slot = h('div', { class: 'slot' });

  const set = (next, push = true) => {
    at = { as: '', ...next, q: tidy(next.q) };
    input.value = at.q;
    settled = Boolean(at.q);
    links();
    change(at, push);
  };
  const place = location.pathname;
  const typed = later(() => {
    if (tidy(input.value) === at.q || location.pathname !== place) return;  // 打ってすぐにほかへ移ったら、呼び戻さない
    const push = settled;
    settled = false;
    at = { ...at, q: tidy(input.value) };
    links();
    change(at, push);
  }, 180, signal);
  const links = () => fill(switcher, VIEWS.map(([to_, name, text]) => h('a', { href: to(to_, at), 'aria-current': to_ === verb ? 'page' : null }, icon(name), text)));

  input.addEventListener('input', event => event.isComposing || typed());
  input.addEventListener('compositionend', typed);
  input.addEventListener('paste', event => {
    const text = event.clipboardData?.getData('text') ?? '';
    // 端末の行を貼ったときは、`-lz:` や `[memory]` を書き方として読まない。1 行の欄なので、改行は空白にする
    if (!/\n./.test(text.trim()) && text.trim().length < 20 && !pasted(text)) return;
    event.preventDefault();
    input.setRangeText(tidy(text), input.selectionStart, input.selectionEnd, 'end');
    set({ q: input.value, as: input.value === tidy(text) && !pasted(text) ? 'text' : at.as });
  });
  links();
  const el = h('div', { class: 'query' },
    h('form', { class: 'find', role: 'search', on: { submit: event => {
      event.preventDefault();
      if (typing(event)) return;
      if (tidy(input.value) === at.q) settled = true;
      else set({ q: input.value, as: at.as }, settled);
    } } }, icon(verb === 'search' ? 'search' : 'filter'), input),
    chips, switcher, told, slot);
  return {
    el, input, set, slot,
    /** 条件を変えたら、結果の頭から見せる。 */
    top: () => el.getBoundingClientRect().top < 0 && scrollTo({ top: 0, behavior: 'instant' }),
    get at() { return at; },
    /** 履歴を行き来したとき。 */
    show(next) {
      at = next;
      input.value = at.q;
      settled = Boolean(at.q);
      links();
    },
    /** サーバーがどう読んで探したか。called は、数の前に付ける言葉。 */
    tell(got, total, called = '') {
      const cut = p => tidy(at.q.slice(0, p.start) + at.q.slice(p.end));
      swap(chips, got?.parts.map(p => h('li', null, h('button', { type: 'button', class: 'chip', 'aria-label': `条件「${p.text}」を外す`, on: { click: () => set({ ...at, q: cut(p) }) } }, p.text, icon('close')))), input);
      swap(told, [h('b', null, `${called}${number(total)} ページ`),
        got?.parts.length ? h('span', null, got.explain) : null,
        at.as === 'text' ? h('span', null, '貼った文を、ただの文字として探しています。', h('button', { type: 'button', class: 'plain-button', on: { click: () => set({ q: at.q }) } }, '検索の書き方として読む')) : got?.plain ? h('span', null, '記号も、ただの文字として探しました。') : null,
        got?.others ? h('span', null, h('button', { type: 'button', class: 'plain-button', on: { click: () => set({ q: at.q, as: 'text' }) } }, `記号をただの文字として読むと ${number(got.others)} ページ`)) : null,
        got?.left ? h('span', { class: 'soft' }, `根拠 ${number(got.left)} 件は読み込みの途中です。`) : null,
        got?.away ? h('span', { class: 'soft' }, `${number(got.away)} ページは本文を取り寄せられず、中を探せません。`) : null,
        got?.missing ? h('span', { class: 'soft' }, `根拠 ${number(got.missing)} 件は取り寄せられず、中を探せません。`) : null], input);
    },
  };
}

/** いまの見方をしおりにはさむボタン。here は、いまの URL と名前を返す。 */
export function markButton(here) {
  const el = h('button', { type: 'button', class: 'small', on: { click: () => toggleMark(...here()) } });
  el.show = () => fill(el, icon('mark'), marked(here()[0]) ? 'しおりを外す' : 'しおりをはさむ');
  onMarks(el, el.show);
  return el;
}

// ---------------------------------------------------------------------------
// 絞り込み
// ---------------------------------------------------------------------------

/** その条件が、もう入っているか。 */
export const has = (q, text) => ` ${q} `.includes(` ${text} `);
/** 括弧の外に OR があるか。そのまま後ろに足すと、OR の右側だけに掛かる。 */
function split(q) {
  let left = q.replace(/"[^"]*"?/g, ' ');
  for (let before = ''; left !== before;) [before, left] = [left, left.replace(/\([^()]*\)/g, ' ')];
  return /(^|\s)OR(\s|$)/.test(left);
}
/** 文字として探している文を、同じ意味の、検索の書き方にする。 */
const spelled = q => q.split(/\s+/).flatMap(w => /[()[\]:："]|^[-/]|^OR$/.test(w) ? w.split('"').filter(Boolean).map(s => `"${s}"`) : w).join(' ');
/** 条件に足す。もう入っていれば外す。 */
export const flip = (bar, text) => {
  const q = bar.at.as === 'text' ? spelled(bar.at.q) : bar.at.q;
  bar.set({ q: has(q, text) ? ` ${q} `.replace(` ${text} `, ' ') : `${split(q) ? `(${q})` : q} ${text}` });
};

/** 当たったページの内訳。押すと条件に足し、もう一度押すと外す。 */
export function facets(rows, bar) {
  const { q } = bar.at;
  const part = (name, field, entries, called = v => v, show = called) => {
    const lines = entries.slice(0, 8).map(([value, count]) => [term(field, called(value)), value, count]);
    if (lines.length < 2 && !lines.some(([text]) => has(q, text))) return null;
    return h('section', null, h('h3', null, name), h('ul', { class: 'facet' }, lines.map(([text, value, count]) => h('li', null, h('button', { type: 'button', 'aria-pressed': has(q, text), data: { same: text }, on: { click: () => flip(bar, text) } },
      field === 'state' ? mark(value) : null, h('span', { class: 'name' }, show(value)), h('span', { class: 'count' }, number(count)))))));
  };
  const states = new Map(tally(rows, r => r.state));
  return [
    part('状態', 'state', ORDER.filter(s => states.has(s)).map(s => [s, states.get(s)]), v => site.states[v]),
    wiki.many ? part('scope', 'scope', tally(rows, r => r.scope)) : part('話題', 'path', tally(rows, r => r.folder === r.scope ? '' : subject(r.path)), v => `${v}/`, topic),
    part('種類', 'type', tally(rows, r => r.type), v => v, typeBoth),
    part('タグ', 'tag', tagged(rows)),
    part('確度', 'confidence', tally(rows, r => r.confidence), v => v, v => SURE[v] ?? v),
    part('書いた人', 'user', tally(rows, r => r.user)),
  ];
}

/** 絞り込みを入れる、たためる枠。右の柱があるときは、その先頭に出る(main.js の settle)。 */
export const facetGuide = slot => {
  const el = h('details', { class: 'guide facets' }, h('summary', null, '絞り込み'), h('div'));
  return {
    el, slot,
    /** 絞れるものが無いときは、枠ごと隠す。other は、押したものが無くなったときに選ぶ所。 */
    show(parts, other) {
      swap(el.lastChild, parts, other);
      el.hidden = !el.lastChild.childElementCount;
      dispatchEvent(new CustomEvent('settle'));
    },
  };
};

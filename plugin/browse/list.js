// 一覧(表)。条件は検索と同じ書き方。並べ替え・まとめ方・列は URL に残るので、しおりにはさめて、人にも渡せる。

import { bare, day, drop, fill, h, icon, later, number, say, swap, titled, when } from './dom.js';
import { unseen } from './mine.js';
import { kept, remember, write } from './nav.js';
import { called, dot, empty, failed, joined, ORDER, pageLink, person, plate, sheet, state, SURE, tally, topic, troubles, typeBoth, typeName, walk } from './parts.js';
import { facetGuide, facets, markButton, queryBar } from './query.js';
import { alive, ask, site, term, to, unknown, wiki } from './store.js';

const collator = new Intl.Collator('ja', { numeric: true });
const texts = of => (a, b) => collator.compare(of(a), of(b));
const numbers = of => (a, b) => of(a) - of(b);
const dates = of => (a, b) => (of(a) > of(b)) - (of(a) < of(b));

// 終わりの行の計算
const mean = of => rows => `平均 ${(rows.reduce((sum, r) => sum + of(r), 0) / rows.length).toFixed(1)}`;
const span = of => rows => {
  const all = rows.map(of).filter(day).sort();
  return all.length ? `${day(all[0])} から ${day(all.at(-1))}` : '';
};
const kinds = of => rows => `${number(tally(rows, of).length)} 種類`;
const states = rows => {
  const count = new Map(tally(rows, called));
  return [...ORDER.map(s => site.states[s]), '使わない'].filter(name => count.has(name)).map(name => `${name} ${number(count.get(name))}`).join('、');
};

// 列。[名前, 比べ方, 出し方, CSV とまとめに使う値, 終わりの行の計算]
const COLUMNS = {
  title: ['題名', texts(r => r.title), r => [unseen(r) ? h('span', { class: 'fresh', title: 'まだ見ていない変更があります' }) : null, pageLink(r.path), troubles(r)], r => bare(r.title), rows => `${number(rows.length)} ページ`],
  state: ['状態', numbers(r => ORDER.indexOf(r.state)), r => state(r), called, states],
  scope: ['scope', texts(r => r.scope), r => r.scope ? plate(r.scope) : '—', r => r.scope, kinds(r => r.scope)],
  folder: ['話題', texts(r => r.folder), r => topic(r.folder) ? h('span', { class: 'whereabouts' }, wiki.many ? null : dot(r.folder), h('a', { href: to(`folder/${r.folder}`) }, topic(r.folder))) : '—', r => topic(r.folder), kinds(r => r.folder)],
  type: ['種類', texts(r => r.type), r => r.type ? h('a', { href: to(`type/${r.type}`), title: typeBoth(r.type) }, typeName(r.type)) : '—', r => typeName(r.type), kinds(r => r.type)],
  tag: ['タグ', texts(r => r.tag.join(' ')), r => joined(r.tag.map(t => h('a', { class: 'tag', href: to(`tag/${t}`) }, t)), ' '), r => r.tag, kinds(r => r.tag)],
  updated: ['更新', dates(r => r.updated), r => when(r.updated), r => day(r.updated), span(r => r.updated)],
  user: ['書いた人', texts(r => r.user), r => r.user ? person(r.user) : '—', r => r.user, kinds(r => r.user)],
  verified: ['確かめた人', texts(r => r.verified.join(' ')), r => r.verified.length ? joined(r.verified.map(person)) : '—', r => r.verified, kinds(r => r.verified)],
  confidence: ['確度', numbers(r => '◎○'.indexOf(r.confidence || '×')), r => SURE[r.confidence] ?? '—', r => r.confidence, null],
  until: ['期限', dates(r => r.until || '9999'), r => r.until ? h('time', { datetime: r.until }, day(r.until) || r.until) : '—', r => day(r.until) || r.until, span(r => r.until)],
  created: ['作成', dates(r => r.created), r => r.created || '—', r => r.created, span(r => r.created)],
  backlinks: ['リンク元', numbers(r => r.backlinks), r => number(r.backlinks), r => r.backlinks, mean(r => r.backlinks)],
  links: ['リンク先', numbers(r => r.links), r => number(r.links), r => r.links, mean(r => r.links)],
  sources: ['根拠', numbers(r => r.sources), r => number(r.sources), r => r.sources, mean(r => r.sources)],
  size: ['文字数', numbers(r => r.size), r => number(r.size), r => r.size, mean(r => r.size)],
  description: ['説明', texts(r => r.description), r => titled(r.description), r => bare(r.description), null],
  path: ['場所', texts(r => r.path), r => h('code', null, r.path), r => r.path, null],
};
const NUMERIC = new Set(['backlinks', 'links', 'sources', 'size']);
const DOWN = new Set(['updated', 'created', 'backlinks', 'links', 'sources', 'size']);  // 最初に押したとき、大きい方を上にするもの
// 初めに出す列と、その列まで出すのに要る表の幅(rem)。狭い画面では、右の端で列が切れないように、出す列を減らす
const USUAL = { title: 0, state: 0, scope: 38, folder: 47, type: 54, tag: 66, updated: 31, backlinks: 73 };
const NEWEST = '-updated';
const GROUPS = ['', 'scope', 'folder', 'type', 'state', 'tag', 'user', 'verified', 'confidence'];
const STEP = 200;
const field = s => s.replace('-', '');

/** URL から読む。知らない列や並べ方は、無かったことにする。 */
function read(params) {
  const cols = (params.get('cols') ?? '').split(',').filter(c => Object.hasOwn(COLUMNS, c));
  const sort = (params.get('sort') ?? '').split(',').filter(s => Object.hasOwn(COLUMNS, field(s)));
  return { sort: sort.length ? sort : [NEWEST], group: GROUPS.includes(params.get('group')) ? params.get('group') : '', chosen: cols.length ? [...new Set(['title', ...cols])] : null };
}

export async function list({ params, signal }) {
  let at = read(params);
  let wide = 0;         // 表の幅(rem)
  const usual = () => Object.keys(USUAL).filter(c => wide >= USUAL[c] && (c !== 'scope' || wiki.many));
  const cols = () => at.chosen ?? usual();
  let rows = [];
  let got = null;
  let running = null;
  let stuck = false;    // 取り寄せられず、その知らせを出している
  const place = kept().sheet ?? 0;  // 戻ってきたとき、表の中の見ていた所
  const table = sheet({ data: { trail: '' }, tabindex: 0, role: 'region', 'aria-label': 'ページの表' });
  const foot = h('p', { class: 'more-rows' });
  const here = () => to('list', { ...bar.at, sort: at.sort.join() === NEWEST ? '' : at.sort.join(), group: at.group, cols: at.chosen?.join() });
  const bar = queryBar({ verb: 'list', q: params.get('q') ?? '', as: params.get('as') ?? '', label: 'しぼる条件', hint: 'しぼる(例: state:下書き)', signal, change: (_, push) => {
    write(here(), push);
    table.scrollTop = 0;
    bar.top();
    return run();
  } });
  const guide = facetGuide(bar.slot);
  const set = patch => {
    at = { ...at, ...patch };
    write(here(), true);
    draw();
  };
  const group = h('select', { on: { change: () => set({ group: group.value }) } }, GROUPS.map(g => h('option', { value: g }, g ? COLUMNS[g][0] : 'まとめない')));
  const boxes = Object.entries(COLUMNS).map(([key, [name]]) => {
    const box = h('input', { type: 'checkbox', disabled: key === 'title', on: { change: () => {
      const next = Object.keys(COLUMNS).filter(c => c === key ? box.checked : cols().includes(c));
      set({ chosen: next.join() === usual().join() ? null : next });
    } } });
    box.key = key;
    return [box, h('label', { class: 'check' }, box, name)];
  });
  const mark = markButton(() => [here(), bar.at.q ? `一覧: ${bar.at.q}` : at.group ? `一覧: ${COLUMNS[at.group][0]}ごと` : '一覧']);

  async function run() {
    running?.abort();
    const mine = running = new AbortController();
    const { q, as } = bar.at;
    try {
      got = q ? await ask('match', { q, as }, AbortSignal.any([signal, mine.signal])) : null;
      if (running !== mine) return;
      stuck = false;
      rows = got ? got.paths.map(p => wiki.by.get(p)).filter(Boolean) : alive(wiki.rows);
      bar.tell(got, rows.length);
      guide.show(facets(rows, bar), bar.input);
      draw();
    } catch (error) {
      if (error.name === 'AbortError') return;
      stuck = true;
      fill(table, failed(error, run));
    }
  }

  function draw() {
    mark.show();
    note.hidden = rows.some(r => r.state === 'deprecated');
    group.value = at.group;
    for (const [box] of boxes) box.checked = cols().includes(box.key);
    fill(foot);
    if (!rows.length) return void swap(table, empty('当たるページはありません', h('p', { class: 'acts' }, h('button', { type: 'button', on: { click: () => bar.set({ q: '' }) } }, '条件を全部外す'), h('a', { class: 'button', href: to('search', bar.at) }, '一部の語に当たるページを見る'))), bar.input);
    rows.sort((a, b) => {
      for (const s of at.sort) {
        const way = COLUMNS[field(s)][1](a, b) * (s[0] === '-' ? -1 : 1);
        if (way) return way;
      }
      return a.path < b.path ? -1 : 1;
    });
    // まとめるときは、見出しの行も 1 行として、平らな並びにしておく
    const lines = at.group ? grouped(rows, at.group).flatMap(([value, inside]) => [{ value, count: inside.length }, ...inside.map(row => ({ row }))]) : rows.map(row => ({ row }));
    const total = lines.filter(l => l.row).length;
    const body = h('tbody');
    let shown = 0;
    const more = (count, focus) => {
      const start = body.children.length;
      body.append(...lines.slice(shown, shown + count).map(line));
      shown = Math.min(lines.length, shown + count);
      fill(foot, shown < lines.length ? [h('button', { type: 'button', on: { click: () => again(STEP) } }, `次の ${STEP} 行`), h('button', { type: 'button', on: { click: () => again(lines.length) } }, `全部出す(${number(total)} 行)`)] : null);
      if (focus) body.children[start]?.querySelector('a')?.focus();
    };
    const again = count => {
      more(count, true);
      remember({ more: { ...kept().more, lines: shown } });
    };
    more(Math.max(STEP, kept().more?.lines ?? 0));
    swap(table, h('table', null, h('thead', null, h('tr', null, cols().map(head))), body, h('tfoot', null, h('tr', null, cols().map(c => h(c === 'title' ? 'th' : 'td', { class: css(c), scope: c === 'title' ? 'row' : null }, COLUMNS[c][4]?.(rows)))))), bar.input);
    table.refit();
    // 留めてある見出し・集計・題名の列の裏に、キーで選んだリンクが隠れないように
    const [{ tHead, tFoot }] = table.children;
    table.style.scrollPadding = `${tHead.offsetHeight * (at.group ? 2 : 1) + 8}px 8px ${tFoot.offsetHeight + 8}px ${tHead.rows[0].cells[0].offsetWidth + 8}px`;
  }

  const css = c => `c-${c}${NUMERIC.has(c) ? ' to-r' : ''}`;
  const old = wiki.rows.length - alive(wiki.rows).length;
  const note = h('p', { class: 'soft small-note' }, old ? [`この wiki の、廃止の ${number(old)} ページ(まとめた先への案内と、使わないことにしたページ)は、除いています。`, h('a', { href: to('list', { q: term('state', site.states.deprecated) }) }, '見る')] : null);
  const line = ({ row, value, count }) => row
    ? h('tr', { class: row.state }, cols().map(c => h(c === 'title' ? 'th' : 'td', { scope: c === 'title' ? 'row' : null, class: css(c) }, COLUMNS[c][2](row))))
    : h('tr', { class: 'part' }, h('th', { colspan: cols().length, scope: 'colgroup' }, h('span', null, value, h('span', { class: 'count' }, number(count)))));

  /** 見出しを押すと並べ替え。Shift を押しながらだと、いまの順の次の順になる。 */
  function head(c) {
    const i = at.sort.findIndex(s => field(s) === c);
    const down = at.sort[i]?.[0] === '-';
    return h('th', { scope: 'col', 'aria-sort': i === 0 ? down ? 'descending' : 'ascending' : null, class: css(c) }, h('button', { type: 'button', title: 'Shift を押しながら押すと、2 番目の順に足します', on: { click: event => {
      const next = `${(i >= 0 ? !down : DOWN.has(c)) ? '-' : ''}${c}`;
      set({ sort: event.shiftKey ? [...at.sort.filter(s => field(s) !== c), next] : [next] });
      table.querySelector(`thead .c-${c} button`)?.focus();
    } } }, COLUMNS[c][0], i >= 0 ? [icon(down ? 'down' : 'up'), at.sort.length > 1 ? h('span', { class: 'rank' }, i + 1) : null] : null));
  }

  const columns = h('button', { type: 'button', class: 'small' }, icon('list'), '列');
  walk(table, bar.input, 'tbody th[scope=row] > a');
  await run();
  /** 表の幅に合わせて、出す列を決め直す。 */
  const fit = () => {
    const before = cols().join();
    wide = table.offsetWidth / parseFloat(getComputedStyle(document.documentElement).fontSize);
    if (cols().join() !== before && !stuck) draw();
  };
  table.addEventListener('scroll', later(() => remember({ sheet: table.scrollTop }), 250, signal));
  table.addEventListener('click', event => event.target.closest('a[href]') && remember({ sheet: table.scrollTop }), { capture: true });  // 送ってすぐに開いたとき
  return {
    title: '一覧',
    hidden: true,
    body: [bar.el, h('div', { class: 'find-tools' }, h('label', null, 'まとめる', group), columns, drop(columns, 'menu columns', boxes.map(([, label]) => label)),
      h('button', { type: 'button', class: 'small', on: { click: () => save(rows, cols()) } }, icon('save'), 'CSV に保存'), mark), table, foot, note],
    guide,
    after() {  // 戻す位置は、列の数が決まってから決まる
      fit();
      table.scrollTop = place;
      table.fit = fit;
    },
    trail: () => ({ name: '一覧', url: here(), paths: [...new Set([...table.querySelectorAll('tbody th[scope=row] > a')].map(a => a.dataset.path))].slice(0, 200) }),
    async update({ params: next }) {
      at = read(next);
      bar.show({ q: next.get('q') ?? '', as: next.get('as') ?? '' });
      const back = kept().sheet ?? 0;
      await run();
      table.scrollTop = back;
    },
  };
}

/** まとまりごとに分ける。値がいくつもある列(タグなど)では、同じページが何度も出る。 */
function grouped(rows, by) {
  const [, compare, , of] = COLUMNS[by];
  const parts = new Map();
  for (const r of rows) {
    const values = (by === 'folder' ? [r.folder] : by === 'type' ? [r.type] : by === 'tag' ? r.labels : [of(r)].flat()).filter(Boolean);
    for (const v of values.length ? values : [unknown(r)]) {
      if (!parts.has(v)) parts.set(v, []);
      parts.get(v).push(r);
    }
  }
  const last = v => !v || v === unknown({ state: 'away' });
  return [...parts].sort((a, b) => last(a[0]) - last(b[0]) || (by === 'state' ? compare(a[1][0], b[1][0]) : collator.compare(a[0], b[0])))
    .map(([v, inside]) => [v ? by === 'confidence' ? SURE[v] ?? v : by === 'type' ? typeBoth(v) : v.replaceAll('/', ' / ') : '(なし)', inside]);
}

/** 表計算で開ける形。式として動く文字で始まる値は、頭に ' を付けて、ただの文字にする。 */
function save(rows, cols) {
  const cell = value => {
    const text = [value].flat().join('、');
    return `"${(typeof value !== 'number' && /^[=+\-@\t\r]/.test(text) ? `'${text}` : text).replaceAll('"', '""')}"`;
  };
  const lines = [cols.map(c => cell(COLUMNS[c][0])), ...rows.map(r => cols.map(c => cell(COLUMNS[c][3](r) ?? '')))];
  const url = URL.createObjectURL(new Blob(['\ufeff', lines.map(l => l.join(',')).join('\r\n'), '\r\n'], { type: 'text/csv' }));
  const link = h('a', { download: `${wiki.id}-${day(new Date())}.csv` });
  link.setAttribute('href', url);
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  say(`${number(rows.length)} ページを CSV に保存しました`);
}

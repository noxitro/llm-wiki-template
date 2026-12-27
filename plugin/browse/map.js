// 案内図の画面: 全部のページと、そのつながり。位置は場所の名前で決まるので、何度開いても同じ所にある。
// 絞り込みは、ほかを薄くするだけで、動かさない。1 つ選ぶと、つながりをたどり、右に本文が出る。

import { bare, day, fill, h, icon, later, number, say, swap, titled, tool } from './dom.js';
import { chart } from './chart.js';
import { blocks } from './markup.js';
import { go, kept, remember, write } from './nav.js';
import { address, away, failed, ORDER, paged, state, tally, topic, troubles, typeName, waiting } from './parts.js';
import { flip, has, markButton, queryBar } from './query.js';
import { ask, detail, pageUrl, site, term, to, unread, wiki } from './store.js';
import { square, town, WAYS } from './town.js';

// 色分け。[呼び名, 値(一覧でもよい), 値の見せ方, 検索の書き方]
const COLORS = {
  scope: ['scope', r => r.scope],
  topic: ['話題', r => r.folder, v => `${v.split('/')[0]} の ${topic(v)}`, v => term('path', `${v}/`)],
  type: ['種類', r => r.type, typeName, v => term('type', typeName(v))],
  state: ['状態', r => r.state, v => site.states[v], v => term('state', site.states[v])],
  tag: ['タグ', r => r.tag, v => `#${v}`, v => term('tag', v)],
  user: ['書いた人', r => r.user, v => v, v => term('user', v)],
};
// 重ねる線
const TIES = { topic: '同じ語が多い', mention: '言及', evidence: '同じ根拠', tag: '同じタグ' };
const HUES = 8;    // 見分けられる色の数。これより後ろは、灰色にまとめる
const PLAY = 9000; // 育ち方を、始めから終わりまで見せる時間

const choice = (label, options, value, change) => {
  const el = h('select', { on: { change: () => change(el.value) } }, Object.entries(options).map(([key, name]) => h('option', { value: key, selected: key === value }, [name].flat()[0])));
  return [h('label', null, label, el), el];
};

export async function map({ params, signal }) {
  const read = from => ({ at: wiki.by.has(from.get('at')) ? from.get('at') : '', color: COLORS[from.get('color')] ? from.get('color') : 'scope', by: WAYS[from.get('by')] ? from.get('by') : '',
    ties: TIES[from.get('ties')] ? from.get('ties') : '', depth: Math.min(3, Math.max(1, Number(from.get('depth')) || 1)) });
  let at = read(params);
  let got = null;       // 条件に当たったページ
  let running = null;
  let last = null;      // 育ち方で見せている、最後の日。null なら全部
  let old = '';         // いま図にある町(並べ方と版)
  let tie = {};         // 重ねる線の覚え

  const here = () => to('map', { ...bar.at, at: at.at, color: at.color === 'scope' ? '' : at.color, by: at.by, ties: at.ties, depth: at.depth === 1 ? '' : at.depth });
  const bar = queryBar({ verb: 'map', q: params.get('q') ?? '', as: params.get('as') ?? '', label: '目立たせる条件', hint: '目立たせる(例: state:確定)', signal, change: (_, push) => {
    step(push);
    return run();
  } });
  /** 条件か選んだページが変わったことを、履歴に積む。見えている範囲も一緒に覚えて、戻ったときに同じ所を出す。 */
  const step = push => {
    write(here(), push);
    if (board.ready) remember({ map: board.place });
  };
  const set = patch => {
    at = { ...at, ...patch };
    step(true);
    return apply().catch(stuck);
  };
  const stuck = error => {
    if (error.name !== 'AbortError') fill(aside, failed(error, run));
  };

  // ---------------------------------------------------------------- 部品

  const key = h('div');
  const legend = h('details', { class: 'map-key', open: innerWidth > 760, on: { toggle: () => board.ready && board.paint({}) } }, h('summary', null, '凡例'), key);
  const board = chart({
    press(i, event) {
      const row = board.town.rows[i];
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;  // 点の上のリンクが、別のタブで開く
      event.preventDefault();
      // 2 回押したときの 2 回目は、1 回目で選んだページを開く(縁の近くの点は、選ぶと図が動いて、指の下からずれる)
      if (at.at && (row?.path === at.at || event.detail === 2)) return void go(pageUrl(at.at));
      if (row || at.at) set({ at: row?.path ?? '' });
    },
    moved() {
      remember({ map: board.place });
      if (!at.at) list();
    },
  }, signal, { covers: [legend] });
  const aside = h('div', { class: 'map-side' }, waiting(6));
  const wait = h('p', { class: 'map-wait', role: 'status' }, 'ページを並べています…');
  const told = h('p', { class: 'unseen', role: 'status' });
  const near = tool('here', '', () => {
    board.reveal(at.at ? [spot(at.at), ...board.neighbours(spot(at.at))] : [...board.town.rows.keys()].filter(i => hits()?.has(board.town.rows[i].path)), true);
  });
  const brief = h('div', { class: 'map-brief', hidden: true });  // 右の柱が横に無いときの、選んだページの札(CSS で出し分ける)
  const cover = new ResizeObserver(() => { board.roof = brief.offsetHeight; });  // 隠れている間は 0
  cover.observe(brief);
  signal.addEventListener('abort', () => cover.disconnect());
  const stage = h('div', { class: 'stage' }, board.el, brief, wait, legend, h('div', { class: 'map-tools' }, near, tool('plus', '拡大', () => board.go('in')), tool('minus', '縮小', () => board.go('out')), tool('fit', '全体', () => board.go('fit')), tool('save', '画像に保存', () => picture())));
  const [colorLabel, color] = choice('色分け', COLORS, at.color, value => set({ color: value }));
  const [byLabel, by] = choice('並べ方', WAYS, at.by, value => set({ by: value }));
  const [tiesLabel, ties] = choice('重ねる線', { '': 'なし', ...TIES }, at.ties, value => set({ ties: value }));
  const mark = markButton(() => [here(), at.at ? `案内図: ${bare(wiki.by.get(at.at).title)}` : bar.at.q ? `案内図: ${bar.at.q}` : '案内図']);
  const growth = grown();
  let settled;
  const filled = new Promise(done => { settled = done; });  // 右の欄に、初めて中身が入った
  const spot = path => board.town.now(wiki.by.get(path)) ?? -1;
  const hits = () => got && new Set(got.paths);

  // ---------------------------------------------------------------- 図に写す

  /** 条件を変えたとき。図は動かさず、当たらないページを薄くする。当たったページが 1 つも見えていないときだけ、そこへ寄せる。 */
  async function run() {
    running?.abort();
    const mine = running = new AbortController();
    const { q, as } = bar.at;
    try {
      got = q ? await ask('match', { q, as }, AbortSignal.any([signal, mine.signal])) : null;
      if (running !== mine) return;
      bar.tell(got, got ? got.total ?? got.paths.length : (await town(at.by)).rows.length);
      await apply();
      if (got?.paths.length && !at.at && board.ready && !board.seen().length) near.click();
    } catch (error) {
      stuck(error);
    }
  }

  async function apply() {
    if (at.at && !wiki.by.has(at.at)) {  // 選んでいる間に、消されたか、名前が変わった
      at = { ...at, at: '' };
      write(here());
      say('選んでいたページは、wiki から無くなりました');
    }
    mark.show();
    [color.value, by.value, ties.value] = [at.color, at.by, at.ties];
    const wanted = `${at.by} ${wiki.version}`;
    if (old === wanted) wait.hidden = true;  // 並べている間に、もとの並べ方へ戻した
    else {
      fill(wait, 'ページを並べています…').hidden = false;
      let found;
      try {
        found = await town(at.by);
      } catch (error) {
        return void fill(wait, failed(error, apply));
      }
      if (signal.aborted || wanted !== `${at.by} ${wiki.version}`) return;
      const [before, place] = [old, kept().map];
      const same = before.split(' ')[0] === at.by && before;
      old = wanted;
      wait.hidden = true;
      if (!found.rows.length) return void fill(stage, h('p', { class: 'map-wait' }, 'まだ、ページがありません。'));
      board.show(found, same ? null : () => {
        if (place && !before) return void (board.place = place);  // 戻ってきたとき、読み直したとき
        board.fit();
        if (at.at) board.reveal([spot(at.at), ...board.neighbours(spot(at.at))], true, false);
      });
    }
    paint();
    const i = at.at ? spot(at.at) : -1;
    board.pick(i, at.depth);
    near.hidden = i < 0 && !got?.paths.length;
    near.setAttribute('aria-label', i >= 0 ? '選んだページへ' : '当たったページへ');
    if (at.at) about(at.at);
    else {
      told.textContent = '';
      list();
    }
    if (i >= 0) board.reveal([i]);  // 図の上に出した札の、下に見えるように
    if (at.ties) tieUp(`${at.ties} ${old}`).catch(stuck);  // 計算を待つ間も、図は使える
  }

  /** 重ねる線を取り寄せて、足す。 */
  async function tieUp(key) {
    if (tie.key === key) return;
    let found;
    try {
      found = await ask('ties', { kind: at.ties }, signal);
      if (found.version !== wiki.version) throw new Error('wiki が新しくなっています。上の知らせで反映してから、もう一度選んでください');
    } catch (error) {
      if (error.name === 'AbortError' || key !== `${at.ties} ${old}`) return;
      at = { ...at, ties: '' };
      ties.value = '';
      write(here());
      return void say(`線を出せませんでした。${error.message}`);
    }
    if (key !== `${at.ties} ${old}`) return;
    tie = { key, list: tied(found.edges) };
    board.paint({ ties: tie.list });
  }

  /** 番号は、wiki.rows の順から、図の順に直す。リンクの線と重なるものは、引かない。 */
  function tied(edges) {
    const { now, links, rows } = board.town;
    const there = new Set();
    for (let e = 0; e < links.length; e += 2) there.add(Math.min(links[e], links[e + 1]) * rows.length + Math.max(links[e], links[e + 1]));
    return edges.flatMap(([a, b]) => {
      const [i, j] = [now(wiki.rows[a]), now(wiki.rows[b])];
      return i === undefined || j === undefined || i === j || there.has(Math.min(i, j) * rows.length + Math.max(i, j)) ? [] : [i, j];
    });
  }

  function paint() {
    const { rows } = board.town;
    const [, of, show, written] = COLORS[at.color];
    const all = at.color === 'state' ? ORDER.map(s => [s, rows.filter(r => r.state === s).length]).filter(e => e[1]) : tally(rows, of);
    const hue = new Map(all.slice(0, HUES).map(([value], i) => [value, i + 1]));  // 色は、値に付ける。絞り込んでも、塗り替えない
    const tint = r => at.color === 'scope' ? r.zone : hue.get([of(r)].flat().find(v => hue.has(v))) ?? 0;
    const set = hits();
    board.paint({
      tint: Uint8Array.from(rows, tint), on: set && Uint8Array.from(rows, r => set.has(r.path)), gone: last && Uint8Array.from(rows, r => r.created > last), ties: tie.key === `${at.ties} ${old}` ? tie.list : [],
      grounds: at.color === 'scope' && !at.by ? name => wiki.zones.get(name) ?? 0 : null,
    });
    const entry = ([value, count], i) => h('li', null, h('button', { type: 'button', 'aria-pressed': has(bar.at.q, written(value)), data: { same: written(value) }, on: { click: () => flip(bar, written(value)) } }, h('span', { class: `dot round z${i + 1}` }), h('span', { class: 'name' }, show(value)), h('span', { class: 'count' }, number(count))));
    const more = all.slice(HUES).length;
    const plates = at.color === 'scope' && at.by ? wiki.scopes.map(s => h('li', null, h('span', { class: `dot round ${`z${wiki.zones.get(s.name)}`}` }), s.name)) : null;
    swap(key, [h('ul', null, at.color === 'scope' ? plates : [all.slice(0, HUES).map(entry), more || rows.some(r => !tint(r)) ? h('li', { class: 'soft' }, h('span', { class: 'dot round z0' }), more ? `ほかの ${number(more)} つ` : unread() ? 'なしか、取り寄せ待ち' : 'なし') : null]),
      at.color === 'state' ? null : h('p', { class: 'soft' }, h('span', { class: 'dot round z0' }), '確定', h('span', { class: 'dot round hollow z0' }), unread() ? '確定の前か、取り寄せ待ち' : '確定の前'),
      board.town.roads.length ? h('p', { class: 'soft' }, h('span', { class: 'road-key' }), '話題のつながり(太いほど多い)') : null]);
  }

  // ---------------------------------------------------------------- 右の欄

  /** ページの 1 行。点を押せない人も、ここから、図の中でたどれる。 */
  const line = (i, sign, lead) => {
    const row = board.town.rows[i];
    return h('li', { on: { pointerenter: () => board.point(i), pointerleave: () => board.point(-1), focusin: () => board.point(i), focusout: () => board.point(-1) } }, lead, sign ?? h('span', { class: `dot z${row.zone}`, title: row.scope }), h('a', { href: pageUrl(row.path) }, titled(row.title)),
      tool('here', `「${bare(row.title)}」を図で選ぶ`, () => set({ at: row.path }), { title: '図で選ぶ' }));
  };

  /** 見えている範囲のページ [[番号, 番地]]。紙の地図の索引と同じに、番地の順。同じ番地の中と、番地の無い並べ方では、つながりの多い順。 */
  function index() {
    const all = board.seen().map(i => [i, board.town.way ? '' : square(board.town, i)]);
    return all.sort(([, a], [, b]) => (a > b) - (a < b));
  }

  /** 選んでいないとき: 見えている範囲のページ。図を見ないで読む人には、これが図の代わりになる。 */
  function list() {
    if (!board.ready || signal.aborted) return;
    const seen = index();
    const make = ([i, block]) => line(i, null, block && h('span', { class: 'square' }, block));
    if (brief.contains(document.activeElement)) board.el.focus();
    brief.hidden = true;
    swap(aside, h('section', null, h('h2', null, bar.at.q ? '見えている所の、当たったページ' : '見えている所のページ', h('span', { class: 'count' }, number(seen.length))),
      seen.length ? paged(seen, make, { name: 'seen', first: 30, step: 100, wrap: all => h('ul', { class: 'seen', data: { trail: '' } }, all) }) : h('p', { class: 'soft' }, 'この範囲には、ありません。'),
      h('p', { class: 'soft small-note' }, '点を押すと、つながりと本文が出ます。もう一度押すと、そのページを開きます。')), board.el);
    settled();
  }

  /** 選んだページの、つながりの数と本文。 */
  async function about(path) {
    const row = wiki.by.get(path);
    brief.hidden = false;
    for (const box of aside.querySelectorAll('[name="depth"]')) box.checked = Number(box.value) === at.depth;  // 履歴を戻ると、深さだけが変わることがある
    const steps = h('fieldset', { class: 'choices' }, h('legend', { class: 'unseen' }, 'たどる深さ'), [1, 2, 3].map(n => h('label', null, h('input', { type: 'radio', name: 'depth', value: n, checked: n === at.depth, on: { change: () => set({ depth: n }) } }), n === 1 ? 'となり' : `${n} つ先`)));
    const body = h('div', { class: 'prose tight', tabindex: 0, role: 'region', 'aria-label': '本文' }, waiting(5));
    const close = () => set({ at: '' });
    if (aside.dataset.at !== path || !aside.querySelector('.about-page')) {
      const name = h('a', { href: pageUrl(path) }, titled(row.title));
      const [out, back] = [new Set(row.out), new Set(row.in)];
      const next = [...new Set([...out, ...back])].map(r => [board.town.now(r), r]).filter(([i]) => i !== undefined);
      const way = r => h('span', { class: 'ties-key' }, out.has(r) ? h('span', { class: 'out' }, h('span', { class: 'unseen' }, 'ここから')) : null, back.has(r) ? h('span', { class: 'in' }, h('span', { class: 'unseen' }, 'ここへ')) : null);
      fill(brief, h('p', null, h('a', { href: pageUrl(path) }, titled(row.title))), h('p', { class: 'facts' }, address(row, false), state(row.state), h('button', { type: 'button', class: 'plain-button', on: { click: () => aside.scrollIntoView() } }, 'つながりと本文')), tool('close', '選ぶのをやめる', close));
      board.roof = brief.offsetHeight;
      swap(aside, h('section', { class: 'about-page' },
        h('p', { class: 'acts' }, h('a', { class: 'button', href: pageUrl(path) }, 'ページを開く'), h('button', { type: 'button', on: { click: close } }, icon('close'), '選ぶのをやめる')),
        h('h2', null, name),
        h('p', { class: 'facts' }, address(row), topic(row.folder) ? h('span', null, topic(row.folder)) : null, state(row.state), row.type ? h('span', null, typeName(row.type)) : null, troubles(row)),
        h('p', { class: 'ties-key' }, h('span', { class: 'out' }, `ここから ${number(out.size)}`), h('span', { class: 'in' }, `ここへ ${number(back.size)}`)), steps,
        next.length ? h('details', { class: 'guide near-names' }, h('summary', null, 'つながるページの名前'), paged(next, ([i, r]) => line(i, way(r)), { name: 'near', first: 30, step: 100, wrap: all => h('ul', { class: 'seen' }, all) })) : null, body), name);
      aside.dataset.at = path;
      told.textContent = `${bare(row.title)} を選びました。つながるページは ${number(next.length)}`;
      try {
        const found = await detail(path);
        if (!signal.aborted && aside.contains(body)) fill(body, found.fetched ? blocks(found.blocks) : away());
        for (const head of body.querySelectorAll('[id]')) head.removeAttribute('id');
      } catch (error) {
        fill(body, failed(error));
      }
      settled();
    }
  }

  // ---------------------------------------------------------------- 育ち方

  /** 作られた順に、ページが増えていく様子。 */
  function grown() {
    const days = [...new Set(wiki.rows.map(r => r.created).filter(Boolean))].sort();
    if (days.length < 2) return null;
    const range = h('input', { type: 'range', min: 0, max: days.length - 1, 'aria-label': 'いつまでに作られたページを出すか', on: { input: () => show(Number(range.value)) } });
    range.value = days.length - 1;
    const text = h('output');
    let timer = 0;
    const show = i => {
      range.value = i;
      last = i >= days.length - 1 ? null : days[i];
      range.setAttribute('aria-valuetext', day(days[i]));
      text.textContent = `${day(days[i])} まで ${number(board.town?.rows.filter(r => !(r.created > days[i])).length ?? 0)} ページ`;
      if (board.town) board.paint({ gone: last && Uint8Array.from(board.town.rows, r => r.created > last) });
      if (!at.at) board.town && soon();
    };
    const soon = later(list, 200, signal);
    const halt = () => {
      clearInterval(timer);
      timer = 0;
      button.setAttribute('aria-label', '始めから見る');
      button.replaceChildren(icon('play'));
    };
    const button = tool('play', '始めから見る', () => {
      if (timer) return halt();
      button.setAttribute('aria-label', '止める');
      button.replaceChildren(icon('pause'));
      const since = performance.now() - (last ? PLAY * days.indexOf(last) / (days.length - 1) : 0);
      timer = setInterval(() => {
        const i = Math.min(days.length - 1, Math.floor((performance.now() - since) / PLAY * (days.length - 1)));
        if (i !== Number(range.value) || i === 0) show(i);
        if (i >= days.length - 1) halt();
      }, 60);
    });
    signal.addEventListener('abort', halt);
    range.addEventListener('pointerdown', halt);
    const box = h('details', { class: 'growth', on: { toggle: () => {
      if (!box.open) halt();
      show(days.length - 1);
    }, keydown: event => {
      if (event.key !== 'Escape' || !box.open) return;
      event.stopPropagation();
      box.open = false;
      box.firstChild.focus();
    } } }, h('summary', null, '育ち方'), h('div', null, button, range, text));
    return box;
  }

  async function picture() {
    const url = URL.createObjectURL(await board.picture());
    const link = h('a', { download: `${wiki.id}-map-${day(new Date())}.png` });
    link.setAttribute('href', url);
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // 図の大きさは、画面に置いてから決まる。戻す位置は、その後に右の欄がそろってから決まる
  const ready = Promise.race([Promise.all([run(), filled]), new Promise(done => setTimeout(done, 800))]);
  return {
    title: '案内図',
    hidden: true,
    body: [bar.el, h('div', { class: 'find-tools' }, colorLabel, byLabel, tiesLabel, growth, mark), stage, told],
    aside,
    ready,
    trail: () => ({ name: '案内図', url: here(), paths: index().slice(0, 200).map(([i]) => board.town.rows[i].path) }),
    async update({ params: next }) {
      at = read(next);
      bar.show({ q: next.get('q') ?? '', as: next.get('as') ?? '' });
      await run();
      if (board.ready) remember({ map: board.place });  // 図の中で戻っても、範囲は動かない。次に戻ってきたときも、いま見えている所を出す
    },
  };
}

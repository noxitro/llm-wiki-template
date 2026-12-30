// グラフの画面: 全部のページと、そのつながり。触れると隣だけが残り、つまんで動かせて、寄ると題名が出る。
// 1 つ選ぶと、右に、つながる理由と本文が出る。図を使わない人は、右の一覧から同じものをたどれる。

import { bare, day, fill, h, icon, later, number, say, swap, titled, tool } from './dom.js';
import { graph } from './graph.js';
import { blocks } from './markup.js';
import { go, kept, remember, write } from './nav.js';
import { chosen, choose, forget, GROUPS, LINES, net, rearrange, usualLines } from './net.js';
import { USUAL } from './force.js';
import { away, failed, ORDER, paged, placed, state, tagged, tally, topic, troubles, typeName, waiting } from './parts.js';
import { flip, has, markButton, queryBar } from './query.js';
import { ask, detail, pageUrl, site, subject, term, to, unread, wiki } from './store.js';

// 色分け。[呼び名, 値(一覧でもよい), 値の見せ方, 検索の書き方]
const COLORS = {
  scope: ['scope', r => r.scope, v => v, v => term('scope', v)],
  topic: ['話題', r => subject(r.path), v => topic(v) || v, v => term('path', `${v}/`)],
  type: ['種類', r => r.type, typeName, v => term('type', typeName(v))],
  state: ['状態', r => r.state, v => site.states[v], v => term('state', site.states[v])],
  tag: ['タグ', r => r.labels, v => `#${v}`, v => term('tag', v)],
  user: ['書いた人', r => r.user, v => v, v => term('user', v)],
};
const FORCES = { group: ['まとまり', 0, 3], repel: ['点どうしの間隔', 0.3, 3], link: ['線の引く力', 0, 2.5], distance: ['線の長さ', 0.4, 3], center: ['真ん中へ寄せる力', 0.3, 3] };
const LOOKS = { size: ['点の大きさ', 0.5, 2.5], width: ['線の太さ', 0.5, 3], text: ['題名の出やすさ', 0.4, 3] };
const HUES = 8;    // 見分けられる色の数。これより後ろは、灰色にまとめる
const PLAY = 9000; // 育ち方を、始めから終わりまで見せる時間

export async function map({ params, signal }) {
  const usual = wiki.many ? 'scope' : 'topic';
  const read = from => ({ at: wiki.by.has(from.get('at')) ? from.get('at') : '', color: Object.hasOwn(COLORS, from.get('color')) ? from.get('color') : usual, by: Object.hasOwn(GROUPS, from.get('by')) ? from.get('by') : '',
    only: from.has('only'), lone: from.has('lone'), depth: Math.min(3, Math.max(1, Number(from.get('depth')) || 1)) });
  let at = read(params);
  let got = null;       // 条件に当たったページ
  let running = null;
  let last = null;      // 育ち方で見せている、最後の日。null なら全部
  let old = '';         // いま図にあるもの(まとめ方と版)

  const here = () => to('map', { ...bar.at, at: at.at, color: at.color === usual ? '' : at.color, by: at.by, only: at.only && 1, lone: at.lone && 1, depth: at.depth === 1 ? '' : at.depth });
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
  const panel = h('div', { class: 'map-panel', id: 'map-panel', role: 'group', 'aria-label': 'グラフの設定', hidden: true });
  const board = graph({
    press(i, event) {
      const row = board.net.rows[i];
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;  // 点の上のリンクが、別のタブで開く
      event.preventDefault();
      // 2 回押したときの 2 回目は、1 回目で選んだページを開く
      if (at.at && (row?.path === at.at || event.detail === 2)) return void go(pageUrl(at.at));
      if (row || at.at) set({ at: row?.path ?? '' });
    },
    moved() {
      remember({ map: board.place });
      if (!at.at) list();
    },
  }, signal, { covers: [legend, panel], foot: legend, label: 'ページのグラフ' });
  const aside = h('div', { class: 'map-side' }, waiting(6));
  const wait = h('p', { class: 'map-wait', role: 'status' }, 'つながりを調べています…');
  const told = h('p', { class: 'unseen', role: 'status' });
  const near = tool('here', '', () => {
    const i = spot(at.at);
    board.reveal(at.at ? [i, ...board.net.near[i].keys()] : [...board.net.rows.keys()].filter(j => hits()?.has(board.net.rows[j].path)), true);
  });
  const brief = h('div', { class: 'map-brief', hidden: true });  // 右の柱が横に無いときの、選んだページの札(CSS で出し分ける)
  const cover = new ResizeObserver(() => stage.style.setProperty('--brief', `${brief.offsetHeight + 8}px`));
  cover.observe(brief);
  signal.addEventListener('abort', () => cover.disconnect());
  const dial = h('button', { type: 'button', class: 'small', 'aria-expanded': false, 'aria-controls': 'map-panel', on: { click: () => {
    panel.hidden = !panel.hidden;
    dial.setAttribute('aria-expanded', !panel.hidden);
    if (board.ready) board.paint({});
  } } }, icon('dial'), 'グラフの設定');
  const stage = h('div', { class: 'stage' }, board.el, wait, legend, h('div', { class: 'map-tools' }, near, tool('plus', '拡大', () => board.go('in')), tool('minus', '縮小', () => board.go('out')), tool('fit', '全体', () => board.go('fit')), tool('save', '画像に保存', () => picture())),
    h('div', { class: 'map-top', on: { keydown: event => {
      if (event.key !== 'Escape' || panel.hidden) return;
      event.stopPropagation();
      dial.click();
      dial.focus();
    } } }, dial, panel), brief);
  const mark = markButton(() => [here(), at.at ? `グラフ: ${bare(wiki.by.get(at.at).title)}` : bar.at.q ? `グラフ: ${bar.at.q}` : 'グラフ']);
  let settled;
  const filled = new Promise(done => { settled = done; });  // 右の欄に、初めて中身が入った
  const spot = path => board.net.now(wiki.by.get(path)) ?? -1;
  const hits = () => got && new Set(got.paths);

  // ---------------------------------------------------------------- 設定の欄

  const pick = (label, options, get, change) => {
    const el = h('select', { on: { change: () => change(el.value) } }, Object.entries(options).map(([value, [name]]) => h('option', { value }, name)));
    return [h('label', { class: 'slide' }, h('span', null, label), el), () => { el.value = get(); }];
  };
  const check = (text, get, change, ...more) => {
    const el = h('input', { type: 'checkbox', on: { change: () => change(el.checked) } });
    return [h('label', { class: 'check' }, el, text, more), () => { el.checked = get(); }];
  };
  const slide = ([name, min, max], get, change) => {
    const el = h('input', { type: 'range', min, max, step: 0.05, 'aria-label': name, on: { input: () => (show(), change(Number(el.value))) } });
    const text = h('span', { class: 'soft' });  // output にすると、ラベルがつまみではなく、こちらに付く
    const show = () => {
      text.textContent = `${Math.round(el.value * 100)}%`;
      el.setAttribute('aria-valuetext', text.textContent);
    };
    return [h('label', { class: 'slide' }, h('span', null, name, text), el), () => { el.value = get(); show(); }];
  };
  const counts = Object.fromEntries(Object.keys(LINES).map(k => [k, h('span', { class: 'count' })]));
  const push = later(force => { rearrange(board.net, { force }).catch(stuck); }, 30, signal);
  const settings = {
    絞り込み: [check('当たらないページを隠す', () => at.only, only => set({ only })), check('つながりの無いページを隠す', () => at.lone, lone => set({ lone })), [grown(), () => {}]],
    色とまとまり: [pick('色分け', Object.fromEntries(Object.entries(COLORS).filter(([k]) => k !== 'scope' || wiki.many)), () => at.color, color => set({ color })), pick('まとめ方', GROUPS, () => at.by, by => set({ by }))],
    線: [...Object.entries(LINES).map(([k, [name]]) => check(name, () => chosen().lines.includes(k), on => relate(Object.keys(LINES).filter(x => x === k ? on : chosen().lines.includes(x))), h('span', { class: `line-key${k === 'link' ? ' is-link' : ''}` }), counts[k])),
      check('リンクの向きを矢印で出す', () => chosen().look.arrows, arrows => looks({ arrows }))],
    見せ方: Object.entries(LOOKS).map(([k, text]) => slide(text, () => chosen().look[k], value => looks({ [k]: value }))),
    並べる力: Object.entries(FORCES).map(([k, text]) => slide(text, () => chosen().force[k], value => {
      choose({ force: { ...chosen().force, [k]: value } });
      push(chosen().force);
    })),
  };
  fill(panel, Object.entries(settings).map(([name, parts], i) => h('details', { open: i < 3 }, h('summary', null, name), h('div', null, parts.map(([el]) => el)))), h('button', { type: 'button', class: 'small', on: { click: async () => {
    forget();
    at = { ...at, color: usual, by: '', only: false, lone: false };
    step(true);
    old = '';
    await apply().catch(stuck);
    board.fit();
    say('グラフの設定を、初めに戻しました');
  } } }, icon('again'), '初めの設定に戻す'), mark);
  const looks = patch => {
    choose({ look: { ...chosen().look, ...patch } });
    board.paint(chosen().look);
  };

  /** 引く線を変える。いまの形から、動いて並び直す。 */
  async function relate(kinds) {
    try {
      const next = await rearrange(board.net, { lines: kinds });
      if (signal.aborted) return;
      if (next.failed.length) say(`${next.failed.map(k => LINES[k][0]).join('・')}の線を、まだ出せません。少したってから、もう一度選んでください`);
      board.show(next);
      paint();
      if (at.at) about(at.at, true);
    } catch (error) {
      stuck(error);
    }
  }

  // ---------------------------------------------------------------- 図に写す

  /** 条件を変えたとき。図は動かさず、当たらないページを薄くする。当たったページが 1 つも見えていないときだけ、そこへ寄せる。 */
  async function run() {
    running?.abort();
    const mine = running = new AbortController();
    const { q, as } = bar.at;
    try {
      got = q ? await ask('match', { q, as }, AbortSignal.any([signal, mine.signal])) : null;
      if (running !== mine) return;
      await apply();
      if (signal.aborted || running !== mine) return;
      bar.tell(got, got ? got.total ?? got.paths.length : board.net?.rows.length ?? 0);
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
    const wanted = `${at.by} ${wiki.version}`;
    if (old === wanted) wait.hidden = true;  // 並べている間に、もとのまとめ方へ戻した
    else {
      fill(wait, 'つながりを調べています…').hidden = false;
      let found;
      try {
        found = await net(at.by);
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
        if (at.at) board.reveal([spot(at.at), ...board.net.near[spot(at.at)]?.keys() ?? []], true, false);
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
    if (i >= 0) board.reveal([i]);
  }

  /** 出さない点。育ち方のまだ無いページ、当たらないページ、つながりの無いページ。 */
  function gone() {
    const { rows, near: ties } = board.net;
    const set = at.only ? hits() : null;
    return last || set || at.lone ? Uint8Array.from(rows, (r, i) => (last && r.created > last) || (set && !set.has(r.path)) || (at.lone && !ties[i].size) ? 1 : 0) : null;
  }

  function paint() {
    const { rows, count } = board.net;
    const [, of, show, written] = COLORS[at.color];
    const all = at.color === 'state' ? ORDER.map(s => [s, rows.filter(r => r.state === s).length]).filter(e => e[1]) : at.color === 'tag' ? tagged(rows) : tally(rows, of);
    const own = at.color === usual;  // いつもの色は、ほかの画面の点と同じ
    const hue = own ? wiki.zones : new Map(all.slice(0, HUES).map(([value], i) => [value, i + 1]));  // 色は、値に付ける。絞り込んでも、塗り替えない
    const tint = r => hue.get([of(r)].flat().find(v => hue.get(v))) ?? 0;
    const set = hits();
    board.paint({ tint: Uint8Array.from(rows, tint), hollow: at.color === 'state' ? Uint8Array.from(rows, r => r.state !== 'stable') : null, on: set && Uint8Array.from(rows, r => set.has(r.path)), gone: gone(), ...chosen().look });
    for (const parts of Object.values(settings)) for (const [, show_] of parts) show_();
    for (const [k, el] of Object.entries(counts)) el.textContent = count[k] === undefined ? '' : number(count[k]);
    mark.show();
    const [named, rest] = [all.filter(([v]) => hue.get(v)), all.filter(([v]) => !hue.get(v))];
    const entry = ([value, n]) => h('li', null, h('button', { type: 'button', 'aria-pressed': has(bar.at.q, written(value)), data: { same: written(value) }, on: { click: () => flip(bar, written(value)) } }, h('span', { class: `dot z${hue.get(value)}${at.color === 'state' && value !== 'stable' ? ' hollow' : ''}` }), h('span', { class: 'name' }, show(value)), h('span', { class: 'count' }, number(n))));
    swap(key, h('ul', null, named.map(entry), rest.length || rows.some(r => !tint(r)) ? h('li', { class: 'soft rest' }, h('span', { class: 'dot z0' }), rest.length ? `ほかの ${number(rest.length)} つ` : unread() ? 'なしか、取り寄せ待ち' : 'なし') : null));
  }

  // ---------------------------------------------------------------- 右の欄

  /** ページの 1 行。点を押せない人も、ここから、図の中でたどれる。 */
  const line = (i, more) => {
    const row = board.net.rows[i];
    return h('li', { on: { pointerenter: () => board.point(i), pointerleave: () => board.point(-1), focusin: () => board.point(i), focusout: () => board.point(-1) } }, h('span', { class: `dot z${row.zone}`, title: placed(row) }), h('span', { class: 'short' }, h('a', { href: pageUrl(row.path) }, titled(row.title)), more),
      tool('here', `「${bare(row.title)}」を図で選ぶ`, () => set({ at: row.path }), { title: '図で選ぶ' }));
  };

  /** 選んでいないとき: 見えている範囲のページ。図を見ないで読む人には、これが図の代わりになる。 */
  function list() {
    if (!board.ready || signal.aborted) return;
    const seen = board.seen();
    if (brief.contains(document.activeElement)) board.el.focus();
    brief.hidden = true;
    delete aside.dataset.at;
    swap(aside, h('section', null, h('h2', null, bar.at.q ? '見えている所の、当たったページ' : '見えている所のページ', h('span', { class: 'count' }, number(seen.length))),
      seen.length ? paged(seen, i => line(i), { name: 'seen', first: 30, step: 100, wrap: all => h('ul', { class: 'seen', data: { trail: '' } }, all) }) : h('p', { class: 'soft' }, 'この範囲には、ありません。'),
      h('p', { class: 'soft small-note' }, '点を押すと、つながりと本文が出ます。もう一度押すと、そのページを開きます。')), board.el);
    settled();
  }

  /** 選んだページの、つながりと本文。 */
  async function about(path, again = false) {
    const row = wiki.by.get(path);
    brief.hidden = false;
    for (const box of aside.querySelectorAll('[name="depth"]')) box.checked = Number(box.value) === at.depth;  // 履歴を戻ると、深さだけが変わることがある
    if (!again && aside.dataset.at === path && aside.querySelector('.about-page')) return;
    const steps = h('fieldset', { class: 'choices' }, h('legend', { class: 'unseen' }, 'たどる深さ'), [1, 2, 3].map(n => h('label', null, h('input', { type: 'radio', name: 'depth', value: n, checked: n === at.depth, on: { change: () => set({ depth: n }) } }), n === 1 ? 'となり' : `${n} つ先`)));
    const body = h('div', { class: 'prose tight', tabindex: 0, role: 'region', 'aria-label': '本文' }, waiting(5));
    const close = () => set({ at: '' });
    const me = spot(path);
    const [out, back] = [new Set(row.out), new Set(row.in)];
    const why = (kinds, r) => h('p', { class: 'why' }, kinds.map(k => k !== 'link' ? LINES[k][0] : out.has(r) && back.has(r) ? '互いにリンク' : out.has(r) ? 'ここからリンク' : 'ここへリンク').join('・'));
    const next = [...board.net.near[me] ?? []].sort((a, b) => b[1].includes('link') - a[1].includes('link') || b[1].length - a[1].length);
    const name = h('a', { href: pageUrl(path) }, titled(row.title));
    fill(brief, h('p', null, h('a', { href: pageUrl(path) }, titled(row.title))), h('p', { class: 'facts' }, state(row), h('button', { type: 'button', class: 'plain-button', on: { click: () => aside.scrollIntoView() } }, 'つながりと本文')), tool('close', '選ぶのをやめる', close));
    swap(aside, h('section', { class: 'about-page' },
      h('p', { class: 'acts' }, h('a', { class: 'button small', href: pageUrl(path) }, 'ページを開く'), h('button', { type: 'button', class: 'small', on: { click: close } }, icon('close'), '選ぶのをやめる')),
      h('h2', null, name),
      h('p', { class: 'facts' }, h('span', { class: 'whereabouts' }, h('span', { class: `dot z${row.zone}` }), placed(row)), state(row), row.type ? h('span', null, typeName(row.type)) : null, troubles(row)),
      steps,
      h('h3', null, 'つながり', h('span', { class: 'count' }, number(next.length))),
      next.length ? paged(next, ([i, kinds]) => line(i, why(kinds, board.net.rows[i])), { name: 'near', first: 6, step: 30, wrap: all => h('ul', { class: 'seen' }, all) }) : h('p', { class: 'soft' }, me < 0 ? '廃止や「使わない」のページは、グラフには出しません。' : 'いま引いている線では、どのページともつながっていません。'), body), name);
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

  // ---------------------------------------------------------------- 育ち方

  /** 作られた順に、ページが増えていく様子。 */
  function grown() {
    const days = [...new Set(wiki.rows.map(r => r.created).filter(Boolean))].sort();
    if (days.length < 2) return null;
    const range = h('input', { type: 'range', min: 0, max: days.length - 1, 'aria-label': 'いつまでに作られたページを出すか', on: { input: () => show(Number(range.value)) } });
    range.value = days.length - 1;
    const text = h('output', { class: 'soft' }, '全部');
    let timer = 0;
    const show = i => {
      range.value = i;
      last = i >= days.length - 1 ? null : days[i];
      range.setAttribute('aria-valuetext', day(days[i]));
      text.textContent = last ? `${day(last)} まで` : '全部';
      if (!board.net) return;
      board.paint({ gone: gone() });
      if (!at.at) soon();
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
    return h('div', { class: 'slide' }, h('span', null, '育ち方', text), h('div', { class: 'grow' }, button, range));
  }

  async function picture() {
    const url = URL.createObjectURL(await board.picture());
    const link = h('a', { download: `${wiki.id}-graph-${day(new Date())}.png` });
    link.setAttribute('href', url);
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // 図の大きさは、画面に置いてから決まる。戻す位置は、その後に右の欄がそろってから決まる
  const ready = Promise.race([Promise.all([run(), filled]), new Promise(done => setTimeout(done, 800))]);
  return {
    title: 'グラフ',
    hidden: true,
    body: [bar.el, stage, told],
    aside,
    ready,
    trail: () => ({ name: 'グラフ', url: here(), paths: board.net ? board.seen().slice(0, 200).map(i => board.net.rows[i].path) : [] }),
    async update({ params: next }) {
      at = read(next);
      bar.show({ q: next.get('q') ?? '', as: next.get('as') ?? '' });
      await run();
      if (board.ready) remember({ map: board.place });  // 図の中で戻っても、範囲は動かない。次に戻ってきたときも、いま見えている所を出す
    },
  };
}

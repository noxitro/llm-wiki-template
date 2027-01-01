// 検索の画面。打つたびに結果が変わる。条件の欄は query.js、絞り込みは右の柱。

import { bare, copy, fill, fold, h, icon, number, say, swap, titled } from './dom.js';
import { lit, litInside } from './lit.js';
import { inline, plain } from './markup.js';
import { recent } from './mine.js';
import { kept, remember, write } from './nav.js';
import { empty, failed, pageRow, shortRow, topic, walk } from './parts.js';
import { facetGuide, facets, markButton, queryBar } from './query.js';
import { alive, ask, guess, headingId, pasted, to, wiki } from './store.js';

// 頭の `-` は、いつも「新しい・多い方が上」
const SORTS = { '': 'よく当たった順', '-updated': '更新が新しい順', updated: '更新が古い順', '-created': '作成が新しい順', created: '作成が古い順', title: '題名順', '-title': '題名の逆順', '-backlinks': 'よくリンクされる順', until: '期限が近い順' };
const SHOWN = 50;

/** 探し方の例。押すと、その形で始められる。 */
const WAYS = [
  ['静的リンク LNK2019', '語を並べると、どれも含むページ。エラーの行は、そのまま貼れます'],
  ['"影が 欠ける"', 'この並びのとおりに含む'],
  ['cmake OR ninja', 'どちらかを含む'],
  ['cmake -ninja', 'cmake を含み、ninja を含まない'],
  ['title:リンク', '題名に含む'],
  ['type:Trap', 'はまりどころだけ(ほかに、Decision・Playbook・Finding)'],
  ['tag:build', 'このタグが付いている'],
  ['scope:common', 'この scope にある'],
  ['state:下書き', '下書きだけ(ほかに、確定・要再確認・未点検・廃止・使わない)'],
  ['updated:<30d', 'この 30 日に変わった'],
  ['until:<30d', 'あと 30 日で期限が来る'],
  ['line:(cmake OBJECT)', '同じ行に両方ある'],
  ['has:矛盾', '食い違う記述が残っている'],
  ['backlinks:>3', '4 ページ以上からリンクされている'],
  ['/LNK\\d{4}/', '正規表現'],
];

export async function find({ params, signal }) {
  let sort = SORTS[params.get('sort')] ? params.get('sort') : '';
  let running = null;
  let last = null;    // 最後に出した答え
  const results = h('div', { class: 'results', data: { trail: '' } });
  const here = () => to('search', { ...bar.at, sort });
  const bar = queryBar({ verb: 'search', q: params.get('q') ?? '', as: params.get('as') ?? '', label: '探す語', hint: '語、エラーの行、tag:build …', signal, change: (_, push) => {
    write(here(), push);
    bar.top();
    return run();
  } });
  const guide = facetGuide(bar.slot);
  const order = h('select', { 'aria-label': '並べ替え', on: { change: () => {
    sort = order.value;
    write(here(), true);
    run();
  } } }, Object.entries(SORTS).map(([key, name]) => h('option', { value: key, selected: key === sort }, name)));
  const mark = markButton(() => [here(), `検索: ${bar.at.q}`]);
  const foot = h('div', { class: 'find-tools' }, h('label', null, '並べ替え', order), mark);

  /** 打つ速さに追いつかない分は捨て、返事が来るまでは、前の結果を残しておく。 */
  async function run() {
    running?.abort();
    const mine = running = new AbortController();
    const { q, as } = bar.at;
    mark.show();
    foot.hidden = !q;
    if (!q) {
      guide.show(null);
      last = null;
      bar.tell(null, alive(wiki.rows).length);
      swap(results, ways(bar), bar.input);
      return;
    }
    results.setAttribute('aria-busy', 'true');
    try {
      const most = Math.max(SHOWN, kept().more?.hits ?? 0);
      const got = await ask('find', { q, sort, as, most }, AbortSignal.any([signal, mine.signal]));
      if (running === mine) draw(got);
    } catch (error) {
      if (error.name !== 'AbortError') fill(results, failed(error, run));
    } finally {
      if (running === mine) results.removeAttribute('aria-busy');
    }
  }

  function draw(got) {
    last = got;
    if (got.total || !got.loose) bar.tell(got, got.total);
    else bar.tell(got, got.loose, '一部の語に当たる ');
    const direct = pasted(bar.at.q);
    guide.show(facets(got.paths.map(p => wiki.by.get(p)).filter(Boolean), bar), bar.input);
    foot.hidden = !got.hits.length;
    const all = got.total + got.loose;
    let from = got.hits.length;
    const make = (hits, start) => hits.flatMap((hit, i) => [start + i === got.total && got.loose ? apart(got) : null, one(hit, got.words)]);
    const list = h('div', { class: 'rows hits' }, make(got.hits, 0));
    const next = h('button', { type: 'button', class: 'more', on: { click: async () => {
      next.disabled = true;
      try {
        const more = await ask('find', { q: bar.at.q, as: bar.at.as, sort, from, most: SHOWN }, signal);
        const added = make(more.hits, from).filter(Boolean);
        list.append(...added);
        from += more.hits.length;
        remember({ more: { ...kept().more, hits: from } });
        added.find(el => el.matches('article'))?.querySelector('a').focus();
      } catch (error) {
        if (error.name !== 'AbortError') say(error.message);
      } finally {
        next.disabled = false;
        label();
      }
    } } });
    const label = () => {
      next.hidden = from >= all;
      next.textContent = `次の ${number(Math.min(SHOWN, all - from))} 件(${number(all)} 件中 ${number(from)} 件)`;
    };
    label();
    swap(results, [direct ? h('div', { class: 'direct' }, h('h2', null, '貼った場所のページ'), pageRow(direct)) : null,
      got.hits.length ? [list, next] : direct ? null : nothing(bar, got.away)], bar.input);
  }

  walk(results, bar.input);
  await run();
  return {
    title: '検索',
    hidden: true,
    body: [bar.el, foot, results],
    guide,
    focus: bar.at.q ? null : bar.input,
    trail: () => last && { name: '検索の結果', url: here(), paths: last.paths.slice(0, 200) },
    async update({ params: next }) {
      sort = SORTS[next.get('sort')] ? next.get('sort') : '';
      order.value = sort;
      bar.show({ q: next.get('q') ?? '', as: next.get('as') ?? '' });
      await run();
    },
  };
}

const apart = got => got.total ? h('h2', { class: 'apart' }, `一部の語だけに当たる ${number(got.loose)} ページ`) : h('p', { class: 'soft' }, '全部の語に当たるページはありません。近い順に並べています。');

/** 1 件。当たった行を、すぐ上の見出しと一緒に見せる。見出しそのものに当たったときは、見出しだけ。 */
function one(hit, words) {
  const row = wiki.by.get(hit.path);
  if (!row) return null;
  const at = (l, name, text) => h('a', { class: name, href: to(`page/${row.path}`, { find: words }, l.at ? headingId(l.at) : ''), data: { path: row.path } }, text);
  const line = l => h('li', null, l.line.length ? [at(l, 'hit-at', l.heading || '本文'), ' ', l.code ? h('code', null, lit(plain(l.line), words)) : litInside(inline(l.line), words)]
    : [h('span', { class: 'soft' }, '見出し '), at(l, '', lit(l.heading, words))]);
  const list = h('ul', { class: 'hit-lines' }, hit.lines.map(line));
  const rest = hit.more ? h('button', { type: 'button', class: 'plain-button', on: { click: async () => {
    rest.disabled = true;
    try {
      fill(list, (await ask('lines', { path: hit.path, w: words })).map(line));
      list.querySelector('a').focus({ preventScroll: true });
      rest.remove();
    } catch (error) {
      rest.disabled = false;
      say(error.message);
    }
  } } }, `このページの、ほか ${number(hit.more)} 行`) : null;
  // 根拠の中で当たったとき。エラーの全文は、ページでなく根拠にあることが多い
  const { proof } = hit;
  const inside = proof ? h('div', { class: 'hit-proof' }, h('p', null, '根拠「', h('a', { href: to(`page/${row.path}`, { proof: proof.id, find: words }) }, titled(proof.title)), '」の中'), h('ul', { class: 'hit-lines' }, proof.lines.map(l => h('li', null, h('code', null, lit(l.x, words)))))) : null;
  const show = text => titled(text, t => lit(t, words));
  return pageRow(row, { title: show(row.title), about: show(row.description), params: { find: words }, extra: [
    hit.lines.length || inside || hit.was ? null : unseenWhy(row, words, hit.got),
    hit.was ? h('p', { class: 'soft' }, `「${bare(hit.was.title)}」から移ったページ`) : null, hit.lines.length ? list : null, rest, inside,
    hit.lack?.length && row.state !== 'away' ? h('p', { class: 'soft' }, `当たらなかった語: ${hit.lack.join('、')}`) : null] });
}

/** 当たった語が、行のどこにも見えないときに、どこに当たったのか。near は、語の一部だけが当たったとき。 */
function unseenWhy(row, words, near) {
  const inside = text => words.some(w => fold(text).includes(w));
  if (!words.length || inside(row.title) || inside(row.description) || inside(topic(row.folder)) || inside(row.scope)) return null;
  const [name, text] = [['探すための語', row.keyword.find(inside)], ['タグ', row.tag.find(inside)], ['場所', inside(row.path) && row.path]].find(([, found]) => found) ?? [];
  if (!name && (near || row.has.includes('unreadable') || row.state === 'away')) return null;  // 本文に見えているかもしれないので、言い切らない
  return h('p', { class: 'soft' }, name ? [`${name}「`, lit(text, words), '」に当たったページ'] : 'コードの種類か、リンクの行き先などに当たったページ');
}

/** 1 件も無いとき。書かれていない、で終わらせず、次に何ができるかを出す。away は、本文を取り寄せられず、中を探せなかったページの数。 */
function nothing(bar, away) {
  const { q } = bar.at;
  const code = /\b(?=[A-Za-z]*\d)[A-Za-z]{1,8}[-_]?\d{2,}\b/.exec(q)?.[0];
  const close = guess(q.split(/\s+/)[0], 5).map(f => f.row);
  const acts = [
    code && code !== q ? h('button', { type: 'button', on: { click: () => bar.set({ q: code }) } }, `番号の「${code}」だけで探す`) : null,
    q.includes(' ') ? h('button', { type: 'button', on: { click: () => bar.set({ ...bar.at, q: q.split(/\s+/).slice(0, -1).join(' ') }) } }, '最後の条件を外す') : null,
    h('a', { class: 'button', href: to('list', { group: 'folder' }) }, '話題の目次から探す'),
    away ? null : h('button', { type: 'button', on: { click: () => copy(`次のことは、まだ wiki に無い。調べて、分かったことを根拠と一緒に wiki に書いて:\n${q}`, 'AI に頼む文をコピーしました') } }, icon('copy'), 'AI に調べてもらう文をコピー'),
  ];
  return [empty(away ? '見つかりませんでした' : 'まだ書かれていないようです', away ? `本文を取り寄せられず、中を探せていないページが ${number(away)} あります。つながってから、もう一度探してください。` : null, '別の言い方か、エラーコードなどの短い語で探すと、見つかることがあります。', h('p', { class: 'acts' }, acts)), close.length ? [h('h2', null, '題名の近いページ'), h('ul', { class: 'plain' }, close.map(r => shortRow(r)))] : null];
}

/** まだ何も打っていないとき。書き方を、押して試せる形で見せる。 */
function ways(bar) {
  const seen = recent(5);
  return [h('h2', null, '探し方'), h('ul', { class: 'ways' }, WAYS.map(([text, what]) => h('li', null, h('button', { type: 'button', on: { click: () => bar.set({ q: text }) } }, h('code', null, text)), h('span', null, what)))),
    seen.length ? [h('h2', null, '最近見たページ'), h('ul', { class: 'plain' }, seen.map(r => shortRow(r)))] : null];
}

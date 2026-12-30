// 信じてよいか: 題名のすぐ下に出す 1 行と帯、「違っていたら」の頼み方。

import { ago, bare, copy, day, h, icon, number } from './dom.js';
import { away, dated, ending, joined, pageLink, person, state, SURE, until } from './parts.js';
import { github } from './store.js';

/** 帯にするのは、いちばん重い困りごと 1 つだけ(いくつも並べると、どれも読まれない)。重い順。 */
const WORST = ['deprecated', 'unreadable', 'unchecked', 'unreviewed', 'contradiction', 'stale', 'pending'];
export const worst = row => WORST.find(name => row.state === name || row.has.includes(name)) ?? '';

/** 使い方を先に、理由を後に。使い方の言葉は、AI の読む決まり(rules/query.md)と同じ。 */
function line(found) {
  const { trust: t, verified } = found;
  const at = t.checks.find(c => c.counted)?.at;
  const checked = [joined(verified.map(person)), ' の AI が ', dated(at), `(${ago(at)})に`];
  return {
    stable: ['前提にしてよいページです。', t.user ? [person(t.user), ' の AI が書き、'] : null, checked, 'もう一度確かめ、その記録を根拠に付けました。'],
    draft: ['手がかりに使うページです。', t.user ? [person(t.user), ' の AI が ', dated(t.at), ' に書きました。'] : null, t.own ? '書いた後に、もう一度確かめた記録がまだありません' : 'ほかの人の AI は、まだ確かめていません', verified.length ? `(あと ${t.needed - verified.length} 人)` : null, '。'],
    stale: ['手がかりに使うページです。', checked, !day(t.until) ? `確かめましたが、書いてある期限「${t.until}」を、日時として読めません。` : t.given ? ['確かめましたが、書いてある期限(', dated(t.until), ')を過ぎました。間違いが見つかったわけではありません。'] : `確かめてから、期限の ${number(t.days)} 日を過ぎました。間違いが見つかったわけではありません。`],
    unchecked: found.odd ? [`正しいとみなさないでください。status に、この wiki が知らない値「${found.odd}」が書いてあります。`] : ['正しいとみなさないでください。だれが、何を根拠に書いたかの記録がありません。'],
    deprecated: found.successor && found.successor !== found.path ? ['このページは、', pageLink(found.successor), ' にまとめられました。']
      : found.closed ? [ending(found.closed, found.closed.scope ? `scope ${found.closed.scope} ごと、使わないことになりました。` : '使わないことにしたページです。'), '本文は、前のまま残っています。'] : ['このページは、もう使われていません。'],
  }[found.state];
}

/** 何で確かめたか。 */
function basis(found) {
  const { trust: t, confidence } = found;
  const facts = [SURE[confidence] ? `${SURE[confidence]}もの(確度 ${confidence})` : null, found.sources.length ? h('a', { href: '#sources' }, `根拠 ${number(found.sources.length)} 件`) : '根拠なし',
    t.until && found.state === 'stable' ? ['確かめ直す期限 ', dated(t.until), `(${until(t.until)})`] : null];
  if (t.when && ['stable', 'draft'].includes(found.state)) facts.push(`次のことが起きていたら、確かめ直す: ${t.when}`);
  return h('p', { class: 'basis' }, facts.filter(Boolean).map(f => h('span', null, f)));
}

/** 状態の理由だけでは伝わらない、いちばん重い困りごと。 */
function band(found) {
  const name = worst(found);
  const text = {
    unreadable: () => ['ページの書き方が壊れていて、読み取れません。書いてあるままを見せています。'],
    unreviewed: () => ['このページは、公開前の審査を通らずに入りました。'],
    contradiction: () => ['食い違う記述が残っています。まだ決着していないので、両方の根拠を見てください。', h('a', { href: '#conflict' }, 'その場所へ')],

    pending: () => ['この PC にだけある変更が入っています。まだ、ほかの人には見えていません。'],
  }[name]?.();
  return text ? h('p', { class: `band${name === 'pending' ? ' quiet' : ''}` }, icon(name === 'pending' ? 'help' : 'caution'), h('span', null, text)) : null;
}

/** 食い違いが、相手のページの側に書いてあるとき。ほかに帯があれば(banded)、帯を 2 つにせず、文で伝える。 */
const against = (paths, banded) => paths.length ? h('p', { class: banded ? 'soft small-note' : 'band' }, banded ? null : icon('caution'), h('span', null, joined(paths.slice(0, 3).map(path => pageLink(path))), paths.length > 3 ? ` ほか ${number(paths.length - 3)} ページ` : null, ' に、このページと食い違う記述があります。まだ決着していないので、両方の根拠を見てください。')) : null;

export function trust(found) {
  if (!found.fetched) return h('div', { class: 'trust-of' }, away());
  const heavy = worst(found);
  const loud = ['deprecated', 'unchecked', 'stale'].includes(heavy);
  return h('div', { class: 'trust-of' },
    h('div', { class: `trust${loud ? ' loud' : ''} ${found.state}` }, state(found), h('div', null, h('p', null, line(found)), ['stable', 'draft', 'stale'].includes(found.state) ? basis(found) : null)),
    band(found),
    against(found.against, heavy && heavy !== 'pending'),
    found.question ? h('p', { class: 'soft small-note' }, `人に聞くことが残っています: ${found.question}(答えは、AI に伝えてください)`) : null,
    found.broken.length ? h('p', { class: 'soft small-note' }, `無いページへのリンクが ${number(found.broken.length)} つあります。`) : null);
}

// ---------------------------------------------------------------------------
// 直すのは AI。人は、頼む文を写して渡す。入れるのは場所だけ(題名や本文は、だれが書いたか分からない文なので、頼み文に混ぜない)
// ---------------------------------------------------------------------------

const ASKS = [
  ['正しいか確かめてもらう', path => `wiki の ${path} を手元で確かめて、合っていれば確かめた記録を足し、違っていれば直して。`],
  ['違う所を直してもらう', path => `wiki の ${path} を直して。違っている所: `],
  ['もう要らないかを見てもらう', path => `wiki の ${path} は、もう要らないかもしれない。確かめて、要らなければ「使わない」にして。`],
];
const AGAIN = [['また使えるようにしてもらう', (path, scope) => `wiki の ${scope ? `scope ${scope} ` : path} を、また使えるようにして。`]];

/** 本文の終わりに置く「違っていたら」。 */
export const wrong = ({ path, closed }) => h('section', { class: 'wrong', 'aria-label': closed ? 'また使うなら' : '違っていたら' }, h('h2', null, closed ? 'また使うなら' : '違っていたら'), h('p', { class: 'soft' }, 'この画面では直せません。頼む文をコピーして、Claude Code か Copilot に貼ってください。'),
  h('div', { class: 'asks' }, (closed ? AGAIN : ASKS).map(([name, text]) => h('button', { type: 'button', class: 'small', on: { click: () => copy(text(path, closed?.scope), '頼む文をコピーしました') } }, icon('copy'), name))));

/** チャットに貼って、ほかの人に渡す形。GitHub の URL は、この PC の外でも開ける。 */
export const forTeam = row => [bare(row.title), row.path, github(row.path)].filter(Boolean).join('\n');

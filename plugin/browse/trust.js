// 信じてよいか: 題名のすぐ下に出す 1 行と帯、「違っていたら」の頼み方。

import { ago, bare, copy, day, h, icon, number } from './dom.js';
import { away, dated, joined, pageLink, person, state, SURE, until } from './parts.js';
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
    stale: ['手がかりに使うページです。', checked, `確かめてから、期限の ${number(t.days)} 日を過ぎました。間違いが見つかったわけではありません。`],
    unchecked: ['正しいとみなさないでください。だれが、何を根拠に書いたかの記録がありません。'],
    deprecated: found.successor && found.successor !== found.path ? ['このページは、', pageLink(found.successor), ' にまとめられました。'] : ['このページは、もう使われていません。'],
  }[found.state];
}

/** 何で確かめたか。 */
function basis(found) {
  const { trust: t, confidence } = found;
  const facts = [SURE[confidence] ? `${SURE[confidence]}もの(確度 ${confidence})` : null, found.sources.length ? h('a', { href: '#sources' }, `根拠 ${number(found.sources.length)} 件`) : '根拠なし',
    t.until && found.state === 'stable' ? ['確かめ直す期限 ', h('time', { datetime: t.until }, day(t.until)), `(${until(t.until)})`] : null];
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

export function trust(found) {
  if (!found.fetched) return h('div', { class: 'trust-of' }, away());
  const loud = ['deprecated', 'unchecked', 'stale'].includes(worst(found));
  return h('div', { class: 'trust-of' },
    h('div', { class: `trust${loud ? ' loud' : ''} ${found.state}` }, state(found.state), h('div', null, h('p', null, line(found)), ['stable', 'draft', 'stale'].includes(found.state) ? basis(found) : null)),
    band(found),
    found.broken.length ? h('p', { class: 'soft small-note' }, `無いページへのリンクが ${number(found.broken.length)} つあります。`) : null);
}

// ---------------------------------------------------------------------------
// 直すのは AI。人は、頼む文を写して渡す。入れるのは場所だけ(題名や本文は、だれが書いたか分からない文なので、頼み文に混ぜない)
// ---------------------------------------------------------------------------

const ASKS = [
  ['正しいか確かめてもらう', path => `wiki の ${path} を手元で確かめて、合っていれば確かめた記録を足し、違っていれば直して。`],
  ['違う所を直してもらう', path => `wiki の ${path} を直して。違っている所: `],
  ['もう要らないかを見てもらう', path => `wiki の ${path} は、もう要らないかもしれない。確かめて、要らなければ廃止にして。`],
];

/** 本文の終わりに置く「違っていたら」。 */
export const wrong = path => h('section', { class: 'wrong', 'aria-label': '違っていたら' }, h('h2', null, '違っていたら'), h('p', { class: 'soft' }, 'この画面では直せません。頼む文をコピーして、Claude Code か Copilot に貼ってください。'),
  h('div', { class: 'asks' }, ASKS.map(([name, text]) => h('button', { type: 'button', class: 'small', on: { click: () => copy(text(path), '頼む文をコピーしました') } }, icon('copy'), name))));

/** チャットに貼って、ほかの人に渡す形。GitHub の URL は、この PC の外でも開ける。 */
export const forTeam = row => [bare(row.title), row.path, github(row.path)].filter(Boolean).join('\n');

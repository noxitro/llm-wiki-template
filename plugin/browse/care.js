// 見直し: 読む人が困るページと、これから手を入れるとよいページを、理由ごとに。直すのは AI なので、頼む文をコピーできるようにする。

import { copy, fill, h, icon, number, titled } from './dom.js';
import { empty, joined, needsCare, paged, pageRow, part, rows as rowsOf, waiting } from './parts.js';
import { alive, ask, site, term, to, unread, wiki } from './store.js';
import { worst } from './trust.js';

/** 読む人が困るもの。1 つのページは、いちばん重い理由の所にだけ出す。[見出し, 説明, AI に頼むこと] */
const HARD = {
  unreadable: ['ページの書き方が壊れています', '読み取れないので、AI が探しても出てきません。AI に書き直してもらいます。', '書き方が壊れていて読み取れない。根拠を取れることだけで、書き直して'],
  unchecked: ['書いた記録がありません(未点検)', 'だれが何を根拠に書いたかが分かりません。確かめ直して、根拠を付けてもらいます。', 'だれが何を根拠に書いたかの記録が無い。手元で確かめ直して、根拠を付けて'],
  unreviewed: ['審査を通らずに入りました', '根拠と読み比べて、合わない文を直してもらいます。', '審査を通らずに入った。根拠と読み比べて、合わない文を直して'],
  contradiction: ['食い違う記述が残っています', '版や環境の違いなら、条件を付けて両方を残します。どちらかが違うなら、確かめて決めます。', '食い違う記述が残っている。条件を付けて両方を残すか、手元で確かめてどちらかに決めて'],
  stale: ['期限を過ぎました(要再確認)', '今も正しいかを、手元で確かめ直してもらいます。', '確かめてから時間がたった。今も正しいかを、手元で確かめ直して'],
  '': ['リンクが切れています', '行き先のページが消えたか、名前が変わっています。', '行き先の無いリンクがある。正しい行き先に直すか、外して'],
};
/** 急がないもの。見つけるのはサーバーで、理由の文の形で分ける。 */
const SOFT = [
  [/^人に聞くこと/, '人の答えを待っています', '見直しでは決められなかったことです。答えを AI に伝えると、そのとおりに直してもらえます。', '人に聞くことが残っている。質問を読んで、選択肢を出して聞いて(ページは、パスでなく題名で質問の文に書き、「分からない」も選べるようにする)。答えのとおりに直し、「分からない」なら、何も変えないで'],
  [/^点検のエラー/, '書き方が決まりに合っていません', 'AI に直してもらいます。', '点検のエラーが出ている。決まりに合うように直して'],
  [/使われていない根拠/, 'まだ文章に使っていない根拠があります', '根拠を読んで、文章に足してもらいます。', '文章に使っていない根拠がある。読んで、足りない事実があれば文章に足して'],
  [/同じ話題かもしれない/, '同じ話題のページがあるかもしれません', '読み比べて、同じ話なら 1 つにまとめてもらいます。', '似たページがある。読み比べて、同じ話なら 1 つにまとめて'],
  [/^確かめ直すきっかけ/, '確かめ直すきっかけが書いてあります', '書いてあることがもう起きたかを、AI に調べてもらいます。', '確かめ直すきっかけが書いてある。もう起きたかを調べて、起きていれば確かめ直して'],
  [/^広すぎるタグ/, '広すぎるタグが付いています', 'たくさんのページに付いていて、絞るのに役立ちません。中身に合う、細かい名前のタグに替えてもらいます。', '広すぎるタグが付いている。中身に合う、細かい名前のタグに替えて'],
  [/抜き取り/, '最近入ったページの抜き取り', '審査が効いているかを見るために、根拠と読み比べます。', '最近入ったページの抜き取り。文章を根拠と読み比べて、合わない文を直して'],
];

/** 下書き。日がたつのを待つと、同じころに書いたものが一度に並ぶので、いつも、古い順に少しずつ出す。 */
function drafts() {
  const pages = alive(wiki.rows).filter(r => r.state === 'draft' && !needsCare(r)).sort((a, b) => (a.updated > b.updated) - (a.updated < b.updated));
  if (!pages.length) return null;
  return section({ name: 'まだ確かめ直していない下書き', what: '確かめた記録が付くと「確定」になります。古い順です。一度に全部でなくてよいので、AI に少しずつ頼みます。', wish: '下書きのまま、だれも確かめていない。手元で確かめて、合っていれば確かめた記録を付けて', pages, key: 'care-drafts', first: 5 });
}

export async function care({ signal }) {
  const hard = h('div');
  const soft = h('div');
  const waits = drafts();
  let timer = 0;
  let told = '';  // いま出している、点検に失敗した知らせ。同じものを出し直すと、読み上げが、そのたびに割り込む
  const load = async () => {
    clearTimeout(timer);
    const got = await ask('care', {}, signal);
    if (got.rows && !(got.failed && got.failed === told)) fill(soft, later(got));
    told = got.failed ?? '';
    if (got.ready && !got.failed || signal.aborted) return;
    if (!got.rows) fill(soft, h('p', { role: 'status', class: 'soft' }, '全部のページを点検しています。初めてのときは、少し時間がかかります。'), waiting(5));
    timer = setTimeout(look, got.ready ? 15000 : 1200);  // 点検に失敗したときは、サーバーが間を置いてやり直す
  };
  // 1 回聞けなくても、あきらめない(サーバーが止まっていることは、上の帯に出る)
  const look = () => load().catch(error => {
    if (signal.aborted) return;
    if (!soft.querySelector('section')) {
      fill(soft, h('p', { class: 'band' }, icon('caution'), error.message));
      told = '';
    }
    timer = setTimeout(look, 5000);
  });
  signal.addEventListener('abort', () => clearTimeout(timer));
  fill(hard, now());
  look();
  const alone = alive(wiki.rows).filter(r => r.has.includes('orphan')).length;
  const soon = alive(wiki.rows).filter(r => r.until && r.state === 'stable' && new Date(r.until) - new Date() < 30 * 86400_000).length;
  return {
    title: '見直し',
    body: h('div', { class: 'care' }, hard, waits, soft),
    aside: part('進め方', [h('p', null, 'この画面は、見つけるだけです。直すのは AI に頼みます。'), h('p', null, '全体をまとめて見直すときは、Claude Code なら ', h('code', null, '/llm-wiki:wiki-lint'), '、Copilot CLI なら ', h('code', null, '/wiki-lint'), ' を呼びます。'),
      soon ? h('p', null, h('a', { href: to('list', { q: `until:<30d state:${site.states.stable}`, sort: 'until' }) }, `あと 30 日で期限が来る ${number(soon)} ページ`)) : null,
      alone ? h('p', null, h('a', { href: to('list', { q: term('has', site.signs.orphan) }) }, `どのページともつながらない ${number(alone)} ページ`)) : null]),
  };
}

const section = ({ name, what, wish, pages, key, extra, like, first = 10 }) => h('section', null, h('h2', null, name, h('span', { class: 'count' }, number(pages.length))), h('p', { class: 'soft' }, what), asks(wish, pages, like),
  paged(pages, r => pageRow(r, { about: false, extra: extra?.(r) }), { name: key, first, step: 40, wrap: rowsOf }));

/** 左の柱の「見直し」と同じ数になる分。 */
function now() {
  const all = wiki.rows.filter(needsCare);
  const left = unread();
  const yet = left ? h('p', { class: 'band' }, icon('caution'), `本文を取り寄せられず、まだ見ていないページが ${number(left)} あります。困るページがあるかは、つながった後で分かります。`) : null;
  if (!all.length) return [yet, empty(left ? '本文を読めたページには、困るものはありません' : '読む人が困るページは、ありません', '矛盾・期限切れ・リンク切れ・記録の無いページが出てくると、ここに並びます。')];
  const groups = Map.groupBy(all, r => Object.hasOwn(HARD, worst(r)) ? worst(r) : '');
  return [yet, h('p', { class: 'lead' }, `読む人が困るページが ${number(all.length)} あります。`), Object.entries(HARD).filter(([key]) => groups.has(key)).map(([key, [name, what, wish]]) => section({ name, what, wish, pages: groups.get(key), key: `care-${key}` }))];
}

function later(got) {
  if (got.failed) return h('p', { class: 'band', role: 'alert' }, icon('caution'), got.failed);
  const twins = text => (/^(\S+)(?: ほか \d+ ページ)? と同じ話題/.exec(text)?.[1].split('、') ?? []).filter(path => wiki.by.has(path));
  const groups = new Map();
  for (const row of got.rows) {
    const page = wiki.by.get(row.path);
    const [, name, what, wish] = SOFT.find(([re]) => re.test(row.why)) ?? [];
    if (!page || !name || needsCare(page) && !twins(row.why).length && !row.why.startsWith('人に聞くこと')) continue;  // 似たページと質問は、上の理由の所には出ない
    if (!groups.has(name)) groups.set(name, { name, what, wish, pages: [], why: new Map() });
    groups.get(name).pages.push(page);
    groups.get(name).why.set(page, row.why);
  }
  const others = got.findings.filter(f => !wiki.by.has(f.where) && f.where !== '質問');  // 質問の残ったページは、上の節に 1 ページずつ出ている
  const why = text => {
    const like = twins(text);
    if (like.length) return h('p', { class: 'soft' }, '似ているページ: ', joined(like.map(path => h('a', { href: to(`page/${path}`), data: { path } }, titled(wiki.by.get(path).title)))));
    return text.startsWith('点検のエラー') ? h('p', { class: 'soft' }, text) : null;
  };
  return [groups.size ? h('h2', { class: 'apart' }, '急がないもの') : null, SOFT.map(([, name], i) => [groups.get(name), i]).filter(([group]) => group).map(([{ why: said, ...rest }, i]) => section({ ...rest, key: `later-${i}`, extra: page => why(said.get(page)), like: page => twins(said.get(page)).join('、') })),
    others.length ? h('section', null, h('h2', null, 'ページのほかで見つかったこと', h('span', { class: 'count' }, number(others.length))), h('ul', { class: 'findings' }, others.slice(0, 50).map(f => h('li', null, h('code', null, f.where), ' ', f.message)))) : null];
}

/** まとめて頼む文。場所だけを入れる(題名や本文は、頼み文に混ぜない)。 */
function asks(wish, pages, like) {
  const some = pages.slice(0, 5).map(r => like?.(r) ? `- ${r.path}(似ているページ: ${like(r)})` : `- ${r.path}`);
  return h('p', null, h('button', { type: 'button', class: 'small', on: { click: () => copy(`wiki の次のページは、${wish}:\n${some.join('\n')}`, `${some.length} ページ分の頼む文をコピーしました`) } }, icon('copy'), pages.length > some.length ? `AI に頼む文をコピー(初めの ${some.length} ページ)` : 'AI に頼む文をコピー'));
}

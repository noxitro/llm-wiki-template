// ヘルプの画面。ページのファイルの先頭に並ぶ項目(OKF の frontmatter)が、画面では何と呼ばれ、何を表すか。
//
// 項目そのものは、pages.py の PAGE_ORDER と common.py の X_ が決める。足したら、ここと、README の「ページの形」にも足す(tests/test_docs.py が見る)。

import { h, icon, titled } from './dom.js';
import { contents } from './page.js';
import { mark, MEANS, ORDER, SURE } from './parts.js';
import { openPrefs } from './prefs.js';
import { headingId, site, to, wiki } from './store.js';

const SPEC = 'https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md';

const inside = (place, text) => h('a', { href: to(place) }, text);
const outside = (url, text) => h('a', { class: 'outside', link: url }, text, icon('out', '(外のサイト)'));

// 項目の組。1 行は [呼び名, ファイルでの名前, 意味, 意味の続き]

const CONTENT = () => [
  ['種類', 'type', 'ページの種類。ファイルには、`Trap` のような英語の名前で書きます。', [inside('types', '種類の一覧'), 'に、それぞれの説明があります。']],
  ['題名', 'title', '何についての知見か。'],
  ['説明', 'description', '結論を 1 文で書いたもの。検索の結果や、話題・種類・タグごとのページの一覧で、題名の下に出ます。'],
  ['タグ', 'tags', '製品・技術・道具の名前か、いくつもの話題にまたがる性質。'],
  ['探すための語', 'x-llm-wiki-keywords', 'エラーコード・別名・略称など。題名や本文に無い言葉でも、ここにあれば検索で当たります。'],
];

const TRUST = rule => [
  ['状態', 'status', '`draft`・`stable`・`deprecated` のどれか。`draft` と `stable` は、この値をそのまま使わず、確かめた記録と期限から決め直したものを、画面に出します。', rule],
  ['確度', 'x-llm-wiki-confidence', `${Object.entries(SURE).map(([sign, what]) => `\`${sign}\` は「${what}」`).join('、')}。`],
  ['確かめ直す期限', 'stale_after', '確定のページは、この日時を過ぎると「要再確認」になります。間違いが見つかったという意味ではありません。'],
  ['期限までの日数', 'x-llm-wiki-valid-days', '変わりやすい題材で、期限をふだんより早めるときだけ書く日数。'],
  ['確かめ直すきっかけ', 'x-llm-wiki-recheck-when', '「foo SDK 4.0 が出たとき」のような出来事。起きていたら、期限の前でも確かめ直します。'],
];

const RECORDS = [
  ['書いた記録', 'generated', '今の文章を、だれの AI が、いつ書いたか。文章を書き換えると、新しくなります。'],
  ['確かめた記録', 'verified', '今の文章を、書いた後にもう一度確かめた記録。文章を書き換えると、それまでの記録は数えなくなります。'],
  ['作った日', 'x-llm-wiki-created', 'このページを、最初に書いた日。'],
];

const IN_RECORDS = [
  ['AI', 'by', '道具とモデルの名前。`claude-code/claude-opus-5-6` のように書きます。'],
  ['日時', 'at', '書いた日時か、確かめた日時。'],
  ['人', 'x-llm-wiki-user', 'その AI を使った人の、GitHub のユーザー名。'],
  ['作業の印', 'x-llm-wiki-session', '同じ作業で書いたか・確かめたかを見分ける、8 文字の印。'],
  ['ほかにかかわった人', 'x-llm-wiki-with', '書いた記録にだけ付きます。今の文章にかかわった、ほかの人。'],
  ['確かめた版', 'x-llm-wiki-read', '確かめた記録にだけ付きます。どの文章を確かめたかを、その文章が書かれた日時で表します。'],
  ['確かめたときの根拠', 'x-llm-wiki-evidence', '確かめた記録にだけ付きます。そのときに付けた根拠の名前(`id`)。'],
  ['自動の見直しの印', 'x-llm-wiki-auto', '確かめた記録にだけ付きます。人が見ていない見直しで確かめた印です。確定に要る人数には数えず、確定したページの期限を延ばすことにだけ使います。確定に 2 人以上が要る wiki では、合わせて 1 人分と数えるので、残りの人も確かめ直すまで、期限が十分に延びないことがあります。'],
];

const SOURCES = [
  ['根拠', 'sources', '主張を裏付ける記録の一覧。1 件ごとに、本文の脚注と同じ名前(`id`)・置き場所(`resource`)・何の記録か(`title`)を書きます。'],
  ['まだ使っていない根拠', 'x-llm-wiki-unused', '集めたものの、本文のどこからも引いていない根拠。'],
];

const IN_SOURCES = [
  ['根拠の形', 'x-llm-wiki-kind', '`command`(コマンドの出力)・`file`(ファイルの抜粋)・`doc`(文書の抜粋)のどれか。'],
  ['もとのファイル', 'x-llm-wiki-from', '抜き出したファイルの場所と版。'],
  ['もとの文書', 'sources', '抜き出した文書の URL。'],
];

const CARE = [
  ['まとめた先', 'superseded_by', '廃止にしたページの代わりに読むページ。'],
  ['「使わない」にした記録', 'x-llm-wiki-closed', '決めた人・日時・理由(`why`)と、また使うときに戻す値(`was`)。'],
  ['人に聞くこと', 'x-llm-wiki-question', 'AI だけでは決められず、人の答えを待っていること(`text`)と、付けた人・日時。'],
  ['見直した日時', 'x-llm-wiki-seen', 'AI が見直しで、最後にこのページを見た日時。'],
  ['人が頼んだ見直しの日時', 'x-llm-wiki-seen-by-person', 'そのうち、人が頼んだ見直しで、最後に見た日時。'],
];

const WRITTEN = ['draft', 'stable', 'deprecated'];  // ファイルの `status` に書く値。ほかの状態は、画面が記録と期限から決める

const fields = rows => h('dl', { class: 'fields' }, rows.map(([name, key, what, more]) => h('div', null,
  h('dt', null, name, key ? h('code', null, key) : h('span', null, 'ファイルには書かれません')),
  h('dd', null, titled(what), more))));

/** この wiki で、ページが確定になる条件。wiki ごとに違う。 */
const settled = () => `この wiki では、${wiki.own ? '書いたときとは別の作業で確かめた記録(書いた人の分も数えます)' : '書いた人とは別の人の AI が確かめた記録'}が ${wiki.needed} 人分そろうと「確定」です。`;

export async function help({ signal }) {
  const outline = [];
  const head = (n, id, x) => {
    outline.push({ n, id, x });
    return h(`h${n}`, { id: headingId(id), tabindex: -1 }, x);
  };
  const rule = h('span', null, settled());
  const slot = h('div');
  const body = h('div', { class: 'help' },
    h('p', null, 'ページのファイルの先頭に並ぶ項目の意味です。太字が呼び名、その下がファイルでの名前です。要らない項目は、ファイルに書かれません。書いてあるままの形は、各ページの「原文」で見られます。'),
    h('p', null, '形式は Open Knowledge Format(OKF)v0.3 です。', h('code', null, 'x-llm-wiki-'), ' で始まる項目は、この wiki で足したもので、ほかは OKF で決まっています。'),
    slot,
    head(2, 'content', 'ページの中身'), fields(CONTENT()),
    head(2, 'trust', '信じてよいか'), fields(TRUST(rule)),
    head(3, 'states', '画面に出る状態'), fields(ORDER.map(name => [[mark(name), site.states[name]], WRITTEN.includes(name) ? name : '', `${MEANS[name]}。${name === 'deprecated' ? 'まとめた先が無いものは、「使わない」と出ます。' : ''}`])),
    head(2, 'records', '書いた記録と、確かめた記録'), fields(RECORDS),
    head(3, 'in-records', '記録の中の項目'), fields(IN_RECORDS),
    head(2, 'sources', '根拠'), fields(SOURCES),
    head(3, 'in-sources', '根拠のファイルの項目'), fields(IN_SOURCES),
    head(2, 'care', '廃止と見直し'), fields(CARE),
    head(2, 'more', 'ここに無いこと'),
    h('ul', null,
      h('li', null, 'ほかの道具が足した項目は、消さずに残します。各ページの「このページの記録」に、元の名前のまま出ます。'),
      h('li', null, 'OKF で決まっている項目の全部は、', outside(SPEC, 'OKF の仕様書'), '(英語)にあります。'),
      h('li', null, '検索の書き方は', inside('search', '検索の画面'), 'に、キーの一覧は', h('button', { type: 'button', class: 'plain-button', on: { click: openPrefs } }, '表示とキー'), 'にあります。')));
  return { title: 'ヘルプ', body, guide: contents({ outline }, slot, signal), renew: () => { rule.textContent = settled(); } };
}

// ページの画面: 題名、信じてよいか、本文、根拠、このページの記録。

import { bare, copy, drop, fill, fold, fresh, h, icon, number, retool, titled, tool } from './dom.js';
import { showEvidence, showNote } from './card.js';
import { changeList } from './changes.js';
import { light } from './lit.js';
import { blocks, inline, plain } from './markup.js';
import { marked, onMarks, toggleMark, visited } from './mine.js';
import { kept, write } from './nav.js';
import { dated, empty, joined, pageLink, person, place, soon, SURE, typeBoth, until } from './parts.js';
import { elsewhere, proofs } from './proof.js';
import { ask, detail, github, headingId, pageUrl, Problem, term, to, wiki } from './store.js';
import { around } from './ties.js';
import { forTeam, trust, wrong } from './trust.js';

const VIEWS = [['', '本文'], ['history', '変更の記録'], ['source', '原文']];

export async function page({ url, name, params, signal }) {
  const row = wiki.by.get(name);
  if (!row) throw new Problem('', 'not_found');
  const found = await detail(name);
  const news = h('div', { role: 'status' });
  const belief = h('div', null, trust(found));
  const slot = h('div', { class: 'slot' });
  const inside = h('div');
  const shelf = proofs(found, signal);
  const ties = around(found, signal);
  const guide = contents(found, slot, signal);
  let view = '';

  function look(next) {
    view = VIEWS.some(([key]) => key === next) ? next : '';
    fill(sight, tabs(name, view));
    if (guide) guide.el.hidden = Boolean(view);
    dispatchEvent(new CustomEvent('settle'));
    fill(inside, view === 'history' ? past(name, signal) : !found.fetched ? slot : view === 'source' ? source(name, signal) : [slot, read(found, shelf), record(found), wrong(found)]);
  }
  const sight = h('div');
  const spot = h('span', null, place(row));
  look(params.get('view') ?? '');
  visited(name);
  return {
    title: found.title,
    heading: titled(found.title),
    above: trailBar(name),
    body: h('article', { class: 'page' }, h('div', { class: 'page-tools' }, tools(row)),
      h('p', { class: 'facts' }, spot, found.type ? h('a', { href: to(`type/${found.type}`) }, typeBoth(found.type)) : null, found.tag.map(t => h('a', { class: 'tag', href: to(`tag/${t}`) }, t))),
      belief, news, sight, inside),
    aside: ties.el,
    guide,
    get ready() { return Promise.race([Promise.all([shelf.ready, ties.ready, inside.firstElementChild.done]), new Promise(done => setTimeout(done, 800))]); },  // 見方を替えたら、その中身も待つ
    after: () => view || arrived(found, shelf, params, url),
    trail: () => kept().trail,
    update(next) {
      if ((next.params.get('view') ?? '') === view || next.params.has('find')) return false;
      look(next.params.get('view') ?? '');
      sight.querySelector('[aria-current]').focus({ preventScroll: true });
      return true;
    },
    renew(changed) {
      const now = wiki.by.get(name);
      if (now?.state === 'away') fill(news, found.fetched ? unseen() : null);
      else if (now?.behind && found.fetched && found.has.includes('pending')) fill(news, unlaid());
      else if (row.behind && found.fetched && now?.has.includes('pending') && now.oid !== found.oid) fill(news, laid());
      else if (now?.oid !== found.oid && (found.fetched || !now)) fill(news, rewritten(now, name, found.fetched));
      else detail(name).then(fresh => {
        fill(spot, place(now));  // ページが増えると、話題の色が変わることがある
        fill(belief, trust(fresh));
        fill(news, fresh.fetched && !found.fetched ? late() : null);
        if (changed.length) ties.again(fresh);
      }, () => {});
    },
  };
}

/** 開いている間に、中身が変わったとき。読んでいる本文は、勝手には変えない。 */
function rewritten(now, name, seen) {
  const text = now ? ['このページが、いま書き換えられました', now.user ? `(${now.user} の AI)` : null, '。', h('a', { href: to(`page/${name}`, { view: 'history' }) }, '違いを見る'), ' ', h('button', { type: 'button', class: 'plain-button', on: { click: reread } }, '新しい方を読む')]
    : ['このページは、いま消されました。', seen ? '見えているのは、消される前の中身です。' : null, h('a', { href: to('changes', { path: name }) }, 'この場所の変更の記録')];
  return h('p', { class: 'band' }, icon('again'), h('span', null, text));
}

/** 開いている間に、今の本文を取り寄せられなくなったとき。変わったのかも、まだ分からない。 */
const unseen = () => h('p', { class: 'band' }, icon('caution'), h('span', null, 'このページの今の本文を、取り寄せられません。見えているのは、前に読んだ中身です。つながると、もう一度取り寄せます。'));

/** この PC の、まだ公開していない変更を、開いている間に重ねられなくなったとき。だれも書き換えていない。 */
const unlaid = () => h('p', { class: 'band' }, icon('caution'), h('span', null, 'この PC にだけある変更を、いまは今のページに重ねられません。見えているのは、前に重ねた中身です。つながると、もう一度重ねます。'));

/** 重ねられずにいた変更を、開いている間に重ねられたとき。書いたのは、開く前。 */
const laid = () => h('p', { class: 'band' }, icon('again'), h('span', null, 'この PC にだけある変更を、今のページに重ねました。', h('button', { type: 'button', class: 'plain-button', on: { click: reread } }, '新しい方を読む')));

/** 取り寄せられなかった本文が、開いている間に届いたとき。 */
const late = () => h('p', { class: 'band' }, icon('again'), h('span', null, '本文を取り寄せました。', h('button', { type: 'button', class: 'plain-button', on: { click: reread } }, '読む')));

/** 変更の記録や原文を見ていても、本文から読み直す。 */
function reread() {
  const here = new URL(location);
  here.searchParams.delete('view');
  write(here.pathname + here.search + here.hash);
  location.reload();
}

const tabs = (name, view) => h('nav', { class: 'tabs', 'aria-label': 'このページの見方' }, VIEWS.map(([key, text]) => h('a', { href: to(`page/${name}`, { view: key }), 'aria-current': key === view ? 'page' : null }, text)));

/** 検索や一覧から開いたとき、結果の中を前後に動く帯。 */
function trailBar(name) {
  const { trail } = kept();
  const at = trail ? trail.paths.indexOf(name) : -1;
  if (at < 0) return null;
  const step = (path, before, text, after) => wiki.by.has(path) ? h('a', { href: pageUrl(path), title: bare(wiki.by.get(path).title) }, before && icon(before), text, after && icon(after)) : h('span', { class: 'off', 'aria-hidden': 'true' }, before && icon(before), text, after && icon(after));
  return h('nav', { class: 'trail', 'aria-label': `${trail.name}の中を動く` },
    h('span', { data: { trail: '' } }, step(trail.paths[at - 1], 'left', '前'), h('b', null, `${number(at + 1)} / ${number(trail.paths.length)}`), step(trail.paths[at + 1], '', '次', 'right')),
    h('a', { href: trail.url, on: { click: event => {
      // 戻ると、結果の画面は、見ていた位置と件数のままになる
      if (event.ctrlKey || event.metaKey || event.shiftKey || !globalThis.navigation?.entries().some(e => e.key === trail.key)) return;
      event.preventDefault();
      navigation.traverseTo(trail.key);
    } } }, `${trail.name}へ戻る`));
}

// ---------------------------------------------------------------------------
// 道具
// ---------------------------------------------------------------------------

function tools(row) {
  const url = to(`page/${row.path}`);
  const names = on => on ? 'しおりを外す' : 'しおりをはさむ';
  const mark = tool('mark', names(marked(url)), () => toggleMark(url, bare(row.title)), { class: `tool${marked(url) ? ' on' : ''}` });
  onMarks(mark, () => {
    retool(mark, 'mark', names(marked(url)));
    mark.classList.toggle('on', marked(url));
  });
  const more = tool('more', 'そのほか');
  const folds = () => [...document.querySelectorAll('.prose .fold')];
  const all = h('li', null, h('button', { type: 'button', on: { click: () => {
    box.hidePopover();
    const open = folds().filter(b => b.getAttribute('aria-expanded') === 'true');
    for (const b of open.length ? open : folds()) b.click();
  } } }, icon('list'), '見出しを全部たたむ・開く'));
  const box = drop(more, 'menu', h('ul', null, all,
    [['場所をコピー', row.path, '場所をコピーしました'], ['リンクをコピー(ほかのページに書く形)', `[${bare(row.title)}](/${row.path}.md)`, 'リンクをコピーしました']].map(([text, what, done]) => h('li', null, h('button', { type: 'button', on: { click: () => {
      box.hidePopover();
      copy(what, done);
    } } }, icon('copy'), text))),
    github(row.path) ? h('li', null, h('a', { link: github(row.path) }, icon('out'), 'GitHub で開く')) : null));
  box.addEventListener('beforetoggle', () => { all.hidden = !folds().length; });
  return [tool('send', '人に送る形でコピー', () => copy(forTeam(row), github(row.path) ? '題名・場所・GitHub の URL をコピーしました' : '題名と場所をコピーしました')), mark, more, box];
}

// ---------------------------------------------------------------------------
// 本文
// ---------------------------------------------------------------------------

function read(found, shelf) {
  const by = new Map(found.sources.map(s => [s.id, s]));
  const prose = h('div', { class: 'prose' }, folding(blocks(found.blocks, Object.fromEntries(found.sources.map(s => [s.id, s.title])), true)));
  prose.querySelector('.told.conflict')?.setAttribute('id', 'conflict');  // 信頼の行の「その場所へ」の行き先
  const show = (note, touched) => {
    const source = by.get(note.dataset.note);
    const other = source && elsewhere(source);
    if (other) showNote(note, other, touched);
    else if (source) showEvidence(note, source.path, source.title, touched);
    else showNote(note, inline(found.defs[note.dataset.note] ?? []), touched);
  };
  prose.addEventListener('click', event => {
    const note = event.target.closest('.cite');
    if (note) show(note, false);
  });
  prose.addEventListener('pointerover', event => {
    const note = event.target.closest('.cite');
    shelf.point(note?.dataset.note);  // 触れただけでも、下の一覧のどれかが分かる
    if (note && event.pointerType === 'mouse') show(note, true);
  });
  const notes = Object.entries(found.defs).map(([id, nodes]) => h('li', { value: found.notes.indexOf(id) + 1 }, inline(nodes)));
  // 冒頭の「要点」があれば、それだけを出す。説明は、検索と一覧のためのもの
  return [found.description && !prose.querySelector(':scope > .gist') && !repeats(found) ? h('p', { class: 'lead' }, titled(found.description)) : null, prose,
    notes.length ? h('section', { class: 'side-notes' }, h('h2', null, '注'), h('p', { class: 'soft' }, '書いた AI の説明です。根拠の記録は付いていません。'), h('ol', null, notes)) : null, shelf.el];
}

/** 説明が、本文の初めの要点とほとんど同じなら、2 回は見せない。 */
function repeats(found) {
  const pairs = text => new Set([...fold(text).replace(/[\s、。`]/g, '')].map((c, i, all) => c + all[i + 1]).slice(0, -1));
  const there = pairs(found.blocks[0]?.t === 'p' ? plain(found.blocks[0].c) : '');
  const mine = [...pairs(found.description)];
  return mine.length > 0 && mine.filter(p => there.has(p)).length / mine.length > 0.6;
}

/** 見出しごとにたためるようにする。たたんだ中も、ブラウザのページ内検索では見つかる。 */
function folding(nodes) {
  const top = [];
  const stack = [];  // [見出しの段, 中身を入れる所]
  const add = node => stack.length ? stack.at(-1)[1].append(node) : top.push(node);
  for (const node of nodes) {
    const level = Number(/^H([2-6])$/.exec(node?.tagName)?.[1]);
    if (!level) {
      add(node);
      continue;
    }
    while (stack.length && stack.at(-1)[0] >= level) stack.pop();
    const box = h('div', { class: 'under', id: fresh('under') });
    const set = hide => {
      if (hide) box.setAttribute('hidden', 'until-found');
      else box.removeAttribute('hidden');
      button.setAttribute('aria-expanded', !hide);
    };
    // ボタンとリンクは、見出しの外に置く(中にあると、見出しの一覧で、どれも同じ言葉から読まれる)
    const button = h('button', { type: 'button', class: 'fold', 'aria-expanded': true, 'aria-controls': box.id, 'aria-label': `節「${node.textContent}」`, on: { click: () => set(!box.hidden) } }, icon('down'));
    box.addEventListener('beforematch', () => set(false));
    add(h('div', { class: `head-of level-${level}` }, button, node, h('a', { class: 'anchor', href: `#${node.id}`, 'aria-label': `見出し「${node.textContent}」へのリンク` }, icon('link'))));
    add(box);
    stack.push([level, box]);
  }
  return top;
}

/** 目次。右の柱が無いときは、本文の前にたたんで置く。 */
export function contents(found, slot, signal) {
  const heads = found.outline.filter(o => o.n <= 4);
  if (heads.length < 2) return null;
  const links = heads.map(o => h('a', { href: `#${headingId(o.id)}` }, o.x));
  const el = h('details', { class: 'guide contents' }, h('summary', null, '目次'), h('nav', { 'aria-label': '目次' }, h('ul', null, heads.map((o, i) => h('li', { class: `at-${o.n}` }, links[i])))));
  const seen = new Set();
  const watch = new IntersectionObserver(all => {
    for (const e of all) seen[e.isIntersecting ? 'add' : 'delete'](e.target.id);
    const at = heads.findIndex(o => seen.has(headingId(o.id)));
    if (at >= 0) links.forEach((a, i) => i === at ? a.setAttribute('aria-current', 'location') : a.removeAttribute('aria-current'));
  }, { rootMargin: '-56px 0px -60% 0px' });
  signal.addEventListener('abort', () => watch.disconnect());
  requestAnimationFrame(() => heads.map(o => document.getElementById(headingId(o.id))).filter(Boolean).forEach(el => watch.observe(el)));
  return { el, slot };
}

/** 書いた人・確かめた人と、項目の全部。 */
function record(found) {
  const { trust: t } = found;
  const KNOWN = new Set(['title', 'description', 'type', 'tags', 'status', 'generated', 'verified', 'sources', 'stale_after', 'superseded_by']);
  const pair = (name, value) => value && value.length !== 0 ? [h('dt', null, name), h('dd', null, value)] : null;
  const proof = id => {
    const s = found.sources.find(s => s.id === id);
    return s?.path && !s.missing && !s.file ? h('a', { href: pageUrl(s.path), data: { path: s.path } }, titled(s.title || id)) : titled(s?.title || id);
  };
  const checks = t.checks.map(c => h('li', null, person(c.user), ` の AI(${c.by || '不明'})、`, dated(c.at), c.counted ? null : h('span', { class: 'soft' }, `。${c.why}`),
    c.evidence.length ? ['。根拠: ', joined(c.evidence.map(proof))] : null));
  return h('details', { class: 'record-of' }, h('summary', null, 'このページの記録'), h('dl', null,
    pair('場所', h('code', null, found.path)),
    pair('書いた AI', t.user ? [person(t.user), ` の ${t.by}`, t.with.length ? ['(', joined(t.with.map(person)), ' と)'] : null] : null),
    pair('書いた日', t.at ? dated(t.at) : null),
    pair('作った日', found.created),
    pair('確かめた記録', checks.length ? h('ul', null, checks) : null),
    pair('確かめ直す期限', t.malformed ? `${t.until}(日時として読めない値)` : t.until ? [dated(t.until), `(${until(t.until)}。${t.given ? 'ファイルに書いてある期限' : `確かめてから ${t.days} 日`})`] : null),
    pair('確かめ直すきっかけ', t.when || null),
    pair('確度', found.confidence ? `${found.confidence} ${SURE[found.confidence] ?? ''}` : null),
    pair('探すための語', found.keyword.length ? joined(found.keyword.map(k => h('a', { href: to('search', { q: term('keyword', k) }) }, k))) : null),
    pair('長さ', `${number(found.size)} 文字`),
    found.moved.length ? pair('ここへ移ってきたページ', joined(found.moved.map(p => pageLink(p, p)))) : null,
    Object.entries(found.props).filter(([key]) => !KNOWN.has(key) && !key.startsWith('x-llm-wiki-')).map(([key, value]) => pair(key, h('code', null, typeof value === 'string' ? value : JSON.stringify(value))))),
    h('p', null, h('a', { href: to('help') }, '項目の意味(ヘルプ)')));
}

// ---------------------------------------------------------------------------
// 着いたとき
// ---------------------------------------------------------------------------

/** 探した語(?find=)を光らせ、いちばん近い所へ。?proof= があれば、その根拠を開いて、その中へ。 */
function arrived(found, shelf, params, url) {
  if (!found.fetched) return;
  const words = params.getAll('find').filter(Boolean);
  const proof = params.get('proof');
  if (proof) return void shelf.show(proof, words);
  if (!words.length) return;
  const prose = document.querySelector('.prose');
  const ranges = light(prose, words);
  if (!url.hash && ranges.length) {
    const top = ranges[0].getBoundingClientRect().top;
    if (top > innerHeight * 0.8) scrollBy({ top: top - innerHeight / 3, behavior: 'instant' });
  }
  const chip = h('p', { class: 'lit-words' }, h('span', { role: 'status' }, ranges.length ? `探した語を ${number(ranges.length)} か所光らせています。` : '探した語は、本文の見える所には、そのままの形では出てきません。'), h('button', { type: 'button', class: 'plain-button', on: { click: () => {
    CSS.highlights?.clear();
    document.querySelector('main h1').focus({ preventScroll: true });
    chip.remove();
    write(to(`page/${found.path}`) + location.hash);
  } } }, '消す'));
  prose.before(chip);
}

// ---------------------------------------------------------------------------
// ほかの見方
// ---------------------------------------------------------------------------

const past = (name, signal) => soon(() => ask('changes', { path: name }, signal), found => found.length ? changeList(found, { path: name, open: true }) : empty(wiki.by.get(name)?.state === 'away' ? 'このページの変更の記録を、いまは読めません' : '変更の記録がありません'), signal, { class: 'history' });

const source = (name, signal) => soon(() => ask('source', { path: name }, signal), ({ text, fetched }) => !fetched ? empty('いまの原文を、取り寄せられません', 'つながるときに、もう一度開いてください。') : [h('p', { class: 'soft' }, 'git に入っているファイルを、書いてあるまま見せています。 ', h('button', { type: 'button', class: 'small', on: { click: () => copy(text, '原文をコピーしました') } }, icon('copy'), 'コピー')), h('pre', { class: 'raw', tabindex: 0 }, h('code', null, text))], signal, { tag: 'section' });

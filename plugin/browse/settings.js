// 人ごとの設定の画面。ブラウザのほかに、Copilot の canvas の枠の中にも出る。
// 選んだら、その場で書く。書く前に確かめるのは、ためてあった書き込みが公開されるときだけ。

import { fill, h, icon, keep, say, swap } from './dom.js';

const main = document.getElementById('main');
// 枠の中では、保存してある鍵を使わない。よそのサイトがこの画面を枠に入れても、切符が無いので、何も見えず、何も変えられない
const framed = window.top !== window;
let token = framed ? '' : keep.get('token', '');
let now = null;     // いまの設定
let typed = '';     // 足そうとしているフォルダ。書けなかったときに、打った文字を残す
let asking = null;  // 確かめている変更 { set, told }

async function call(path, options = {}) {
  let reply;
  try {
    reply = await fetch(path, { cache: 'no-store', ...options, headers: { 'X-Llm-Wiki': token, ...options.headers } });
  } catch {
    throw Object.assign(new Error('設定のサーバーが止まっています。この画面を、もう一度開いてください。'), { status: 0 });
  }
  const body = await reply.json().catch(() => ({}));
  if (reply.ok) return body;
  throw Object.assign(new Error(reply.status === 401 ? 'この画面を開いたときの鍵が、もう使えません。' : body.message ?? `設定を扱えませんでした(${reply.status})。`), { status: reply.status });
}

const send = (set, yes) => call('/api/settings', { method: 'POST', headers: { 'X-Llm-Wiki-Change': encodeURIComponent(JSON.stringify({ set, mark: now.mark, yes })) } });

/** 開くコマンドが URL に付けた 1 回だけの切符を、鍵に替える。 */
async function enter() {
  const ticket = new URLSearchParams(location.hash.slice(1)).get('ticket');
  if (!ticket) return;
  history.replaceState(null, '', location.pathname);
  const reply = await fetch('/api/session', { method: 'POST', headers: { 'X-Llm-Wiki-Ticket': ticket } }).catch(() => null);
  if (!reply?.ok) return;
  token = (await reply.json()).token;
  if (!framed) keep.set('token', token);
}

/** 書いて、結果を画面に出す。ほかの所で変わっていたら、書かずに今の設定を出し直す。 */
async function change(set, back = null) {
  try {
    if (set.submit && !asking) {
      const { told } = await send(set, false);
      if (told.length) {
        asking = { set, told };
        draw();
        main.querySelector('.band button')?.focus();
        return;
      }
    }
    asking = null;
    now = await send(set, true);
    if (set.folder?.path === typed) typed = '';
    draw();
    say(['保存しました。次に始めるセッションから効きます。', ...now.kept.map(line => `${line}。`)].join(''), back && (() => change(back)));
  } catch (error) {
    asking = null;
    if (error.status === 409) {
      now = await call('/api/settings').catch(() => now);
      draw();
      say('ほかの所で設定が変わっていたので、書かずに、今の設定を出し直しました。もう一度選んでください。');
    } else {
      draw();
      say(error.message);
    }
  }
}

/** 読む画面を開く。枠の中には、読む画面を出せず、鍵を持つ窓も開けないので、サーバーに、いつものブラウザで開いてもらう。 */
async function read(event) {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await call('/api/open', { method: 'POST' });
    say('ブラウザで開いています。');
  } catch (error) {
    say(error.message);
  }
  button.disabled = false;
}

const options = (rows, value) => rows.map(([v, name]) => h('option', { value: v, selected: v === value }, name));
const label = url => now.names[url] ?? url;

function choice(name, title, value, set) {
  const rows = now.choices[name];
  const id = `set-${name}`;
  return h('div', { class: 'item' }, h('label', { for: id }, title),
    h('select', { id, 'aria-describedby': `${id}-what`, data: { same: id }, on: { change: event => change(set(event.target.value)) } }, options(rows, value)),
    h('p', { class: 'soft', id: `${id}-what` }, rows.find(([v]) => v === value)?.[2], name === 'everywhere' && value === 'on' ? `(AI への短い案内を、${now.guides.join(' と ')} に置いてあります)` : null));
}

function folder(rule) {
  const { path } = rule;
  const { wiki, write } = rule.above;
  const usual = (name, above) => (above ? `上のフォルダと同じ(${above})` : `いつもの${name}`);
  const pick = (key, name, rows) => h('label', null, name, h('select', { disabled: !rule.used, data: { same: `${key} ${path}` }, on: { change: event => change({ folder: { path, [key]: event.target.value } }) } }, options(rows, rule[key])));
  return h('li', null, h('span', { class: 'place' }, path), h('div', { class: 'set', role: 'group', 'aria-label': path },
    now.wikis.length > 1 || rule.wiki ? pick('wiki', 'wiki', [['', usual(' wiki', wiki && label(wiki))], ...now.wikis.map(u => [u, label(u)])]) : null,
    pick('write', '書き方', [['', usual('書き方', now.choices.write.find(([v]) => v === write)?.[1])], ...now.choices.write]),
    h('label', null, h('input', { type: 'checkbox', checked: !rule.used, data: { same: `off ${path}` }, on: { change: event => change({ folder: { path, off: event.target.checked } }) } }), '使わない'),
    h('button', { type: 'button', class: 'small', 'aria-label': `${path} の設定を消す`, on: { click: () => change({ forget: path }, { folder: rule }) } }, '消す')));
}

function draw() {
  const add = h('input', { type: 'text', id: 'add', name: 'path', value: typed, on: { input: event => { typed = event.target.value; } }, placeholder: now.home, autocomplete: 'off', spellcheck: 'false', autocapitalize: 'none' });
  swap(main, [
    h('h1', { tabindex: '-1' }, 'LLM Wiki の設定'),
    h('p', { class: 'soft' }, 'この PC の、あなたの設定です。選ぶとすぐに保存され、次に始めるセッションから効きます。'),
    now.wikis.length ? h('p', { class: 'read' }, framed ? h('button', { type: 'button', data: { same: 'read' }, on: { click: read } }, icon('out'), 'wiki をブラウザで開く') : h('a', { class: 'button', href: '/', data: { same: 'read' } }, 'wiki を開く')) : null,
    asking ? h('div', { class: 'band', role: 'alert' }, icon('caution'), h('div', null, asking.told.map(line => h('p', null, `${line}。`)), h('p', null, '変えますか?')),
      h('button', { type: 'button', class: 'small', on: { click: () => change(asking.set) } }, '変える'), h('button', { type: 'button', class: 'small', on: { click: () => { asking = null; draw(); } } }, 'やめる')) : null,
    choice('write', '新しいページの書き方', now.write, write => ({ write })),
    choice('everywhere', 'AI が自分から使う所', now.everywhere ? 'on' : 'off', value => ({ everywhere: value === 'on' })),
    choice('submit', 'いつ公開するか', now.submit, submit => ({ submit })),
    now.wikis.length > 1 ? h('div', { class: 'item' }, h('label', { for: 'set-wiki' }, 'いつもの wiki'),
      h('select', { id: 'set-wiki', data: { same: 'set-wiki' }, on: { change: event => change({ wikis: [event.target.value, ...now.wikis.filter(u => u !== event.target.value)] }) } }, options(now.wikis.map(u => [u, label(u)]), now.wikis[0])),
      h('p', { class: 'soft' }, 'フォルダやプロジェクトに決めた wiki が無いときに使う')) : null,
    h('h2', null, 'フォルダごとの設定'),
    h('p', { class: 'soft' }, 'そのフォルダと、その下だけの設定です。プロジェクトの設定より先に効きます。この PC だけに残り、フォルダには何も置きません。'),
    now.folders.length ? h('ul', { class: 'folders' }, now.folders.map(folder)) : null,
    h('form', { on: { submit: event => { event.preventDefault(); typed = add.value; if (typed.trim()) change({ folder: { path: typed } }); } } },
      h('label', { for: 'add' }, 'フォルダの場所'), add, h('button', null, '足す')),
  ], main.querySelector('h1'));
}

async function start() {
  await enter();
  try {
    now = await call('/api/settings');
    draw();
  } catch (error) {
    fill(main, h('h1', null, 'LLM Wiki の設定'), h('p', { class: 'band', role: 'alert' }, icon('caution'), error.message),
      error.status === 401 ? h('p', null, framed ? 'この枠を閉じて、もう一度開いてください。' : 'AI に「wiki の設定を開いて」と頼むと、開き直せます。') : null);
  }
}

start();

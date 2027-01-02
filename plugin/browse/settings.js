// 設定の画面。使い始めるときも、後から変えるときも、ここだけで済む(AI は動かさない)。ブラウザのほかに、Copilot の canvas の枠の中にも出る。
// 部品と保存のしかたは GitHub Primer に合わせる(DESIGN.md の「設定の画面」)。メニューとスイッチは、選ぶとすぐに書く。打つ欄・ラジオ・標準の選ぶ欄は、ボタンを押すまで書かない。
// wiki やプロジェクトのファイルを変えるものと、ためてあった書き込みが公開されるときは、先に見せるか、名前の付いたボタンで行う。

import { drop, fill, h, icon, keep, say, swap, titled } from './dom.js';

const main = document.getElementById('main');
// 枠の中では、保存してある鍵を使わない。よそのサイトがこの画面を枠に入れても、切符が無いので、何も見えず、何も変えられない
const framed = window.top !== window;
let token = framed ? '' : keep.get('token', '');
let now = null;           // いまの設定
let asking = null;        // 確かめている変更 { set, told }
let busy = '';            // いま動かしている操作の名前。終わるまで、ほかの操作は押せない
const typed = {};         // 打っている途中の文字。画面を作り直しても残す
const about = new Map();  // wiki ごとの様子 { state } か { failed }。無ければ、確かめている
let place = null;         // 「プロジェクトで使う」の { folder, now, wiki, scope, write, changed, exposed }
let leaving = null;       // 外すかを確かめている wiki { wiki, left, seen, told }
let tab = 'mine';         // 開いているタブ
let raised = false;       // 「知見の保存先」を、いちばん上に出しているか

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

const ask = asked => call('/api/settings', { method: 'POST', headers: { 'X-Llm-Wiki-Change': encodeURIComponent(JSON.stringify(asked)) } });
const send = (set, yes) => ask({ set, mark: now.mark, yes });

/** 読み直しても残す、プロジェクトのフォルダ。 */
const stay = {
  get: () => { try { return sessionStorage.getItem('llm-wiki:folder') ?? ''; } catch { return ''; } },
  set: value => { try { sessionStorage.setItem('llm-wiki:folder', value); } catch { /* 覚えられなくても、打てば済む */ } },
};

/** 開くコマンドが URL に付けた 1 回だけの切符を、鍵に替える。フォルダも、切符が本物のときだけ受け取る(よそのサイトも、この画面を URL 付きで開ける)。 */
async function enter() {
  const given = new URLSearchParams(location.hash.slice(1));
  const ticket = given.get('ticket');
  history.replaceState(null, '', location.pathname);
  typed.folder = stay.get();
  if (!ticket) return;
  const reply = await fetch('/api/session', { method: 'POST', headers: { 'X-Llm-Wiki-Ticket': ticket } }).catch(() => null);
  if (!reply?.ok) return;
  token = (await reply.json()).token;
  typed.folder = given.get('folder') ?? '';
  stay.set(typed.folder);
  if (!framed) keep.set('token', token);
}

/** 時間のかかる操作を 1 つ動かす。動いている間は、ボタンにそう出し、ほかの操作を止める。できたら true。押したボタンが無くなるときは、next(次に押すもの)へ移る。 */
async function run(name, act, next = '') {
  if (busy) return false;
  busy = name;
  const from = tab;
  let said = '';
  for (const other in failed) if (kin(other) === kin(name)) delete failed[other];
  hush();
  draw();
  try {
    said = await act();
    return true;
  } catch (error) {
    failed[name] = error.message;
    return false;
  } finally {
    busy = '';
    draw();
    const shown = document.getElementById(idOf('failed', name));
    if (shown) shown.focus();
    else if (failed[name] && tab !== from) say(`「${TABS.find(([key]) => key === from)[1]}」タブでした操作が、できませんでした。理由は、そのタブに出ています。`);  // 待つ間にタブを移った
    else if (tab !== from) away() || say(said || `「${TABS.find(([key]) => key === from)[1]}」タブでした操作が、終わりました。`);
    else if (next) onward(main.querySelector(next));
  }
}
/** ひと続きの操作。どれかを押し直したら、前にできなかった理由は、まとめて消す。 */
const kin = name => name.replace(/^(remove|leave|erase) /, 'remove ').replace(/^(preview|write)$/, 'find');
const failed = {};  // 操作の名前 → できなかった理由。押したボタンのそばに出す
const notes = {};   // 操作か部品の名前 → 結果の短い知らせ { text, kind, undo }。次に何かをするまで、そのそばに出しておく
const hush = () => { for (const name in notes) delete notes[name]; };
/** 読み上げにだけ伝える。枠は、最初から置いてある。 */
const hear = text => {
  const box = document.getElementById('heard');
  box.textContent = '';
  clearTimeout(hearing);
  hearing = setTimeout(() => { box.textContent = text; }, 50);  // 同じ文が続いても、読み上げられるように
};
let hearing = 0;
/** 結果を、操作した所のそばに出す。描き直すのは、呼んだ側。 */
const tell = (name, text, kind = 'done', undo = null) => {
  notes[name] = { text, kind, undo };
  hear(text);
};
/** 待つ間にタブを移った人には、そばの知らせが見えないので、画面の隅に出す。できなかったものがあれば、そちらだけにする。出したら true。 */
const away = () => {
  const all = Object.values(notes).filter(({ kind }) => kind !== 'wait');
  const bad = all.filter(({ kind }) => kind === 'bad');
  const shown = bad.length ? bad : all;
  if (!shown.length) return false;
  clearTimeout(hearing);  // 隅の知らせも読み上げられるので、2 回読ませない
  say([...new Set(shown.map(({ text }) => text))].join(''), shown.length === 1 ? shown[0].undo : null);
  return true;
};
const note = name => {
  const { text, kind, undo } = notes[name] ?? {};
  return text ? h('p', { class: `note ${kind}` }, kind === 'wait' ? null : icon(kind === 'bad' ? 'caution' : 'check'), h('span', null, titled(text)),
    undo ? h('button', { type: 'button', class: 'small', data: { same: `undo ${name}` }, on: { click: undo } }, '元に戻す') : null) : null;
};

const button = (name, text, doing, act, props) => h('button', { type: act ? 'button' : 'submit', 'aria-disabled': busy ? 'true' : null, data: { same: name }, on: act ? { click: act } : null, ...props }, busy === name ? doing : text);
const trouble = name => failed[name] ? h('p', { class: 'band', id: idOf('failed', name), tabindex: '-1' }, icon('caution'), h('span', { class: 'says' }, titled(failed[name]))) : note(name);
/** 名前には wiki の URL が入ることがある。空白があると、説明の結び付け(aria-describedby)が切れる。記号だけが違う wiki を、同じ id にしない。 */
const idOf = (kind, name) => `${kind}-${name.replace(/\W/g, c => `-${c.charCodeAt(0).toString(16).padStart(4, '0')}`)}`;
const amiss = new Set();  // 空のまま送ろうとした欄の名前
const lack = (name, text) => amiss.has(name) ? h('p', { class: 'note bad', id: idOf('lack', name) }, icon('caution'), h('span', null, text)) : null;
const clues = (name, hint) => [hint && idOf('what', name), amiss.has(name) && idOf('lack', name)].filter(Boolean).join(' ') || null;
const must = needed => needed ? h('span', { class: 'must', 'aria-hidden': 'true' }, '必須') : null;
/** 入れたら、足りない知らせだけを消す(打っている途中なので、描き直さない)。 */
const mend = (name, inside) => {
  if (!amiss.delete(name)) return;
  document.getElementById(idOf('lack', name))?.remove();
  for (const el of inside.querySelectorAll('[aria-invalid]')) el.removeAttribute('aria-invalid');
};

/** 打つ欄。name は、typed と id に使う名前。 */
const field = (name, title, hint, props) => h('div', { class: 'item' }, h('label', { for: idOf('in', name) }, title, must(props?.required)),
  h('input', { type: 'text', id: idOf('in', name), value: typed[name] ?? '', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', 'aria-describedby': clues(name, hint), 'aria-invalid': amiss.has(name) ? 'true' : null, data: { same: `in-${name}`, need: name }, on: { input: event => { typed[name] = event.target.value; if (event.target.value.trim()) mend(name, event.target.parentElement); } }, ...props }),
  hint ? h('p', { class: 'soft', id: idOf('what', name) }, hint) : null, lack(name, `${title}${/\w$/.test(title) ? ' ' : ''}を入れてください。`));
/** 選んでから、ボタンで送る欄。 */
const picker = (name, title, rows, value, pick, hint) => h('div', { class: 'item' }, h('label', { for: idOf('in', name) }, title),
  h('select', { id: idOf('in', name), disabled: !!busy, 'aria-describedby': clues(name, hint), data: { same: `in-${name}` }, on: { change: event => pick(event.target.value) } }, options(rows, value)),
  hint ? h('p', { class: 'soft', id: idOf('what', name) }, hint) : null);
/** どれか 1 つを選んでから、ボタンで送る。少ない選択肢を、説明ごと見比べられるようにする。 */
const radios = (name, title, rows, value, pick, hint, required = false) => h('fieldset', { class: 'item', 'aria-describedby': clues(name, hint) }, h('legend', null, title, must(required)),
  hint ? h('p', { class: 'soft', id: idOf('what', name) }, hint) : null,
  rows.map(([v, text, what], i) => h('div', { class: 'radio' },
    h('input', { type: 'radio', id: idOf('in', i ? `${name} ${v}` : name), name: idOf('in', name), value: v, checked: v === value, required, disabled: !!busy, 'aria-describedby': what ? idOf('what', `${name} ${v}`) : null, 'aria-invalid': amiss.has(name) ? 'true' : null, data: { same: `in-${name} ${v}`, need: name }, on: { change: event => { pick(v); mend(name, event.target.closest('fieldset')); } } }),
    h('label', { for: idOf('in', i ? `${name} ${v}` : name) }, text),
    what ? h('p', { class: 'soft', id: idOf('what', `${name} ${v}`) }, what) : null)),
  lack(name, 'どれかを選んでください。'));
/** 要る欄が空なら、送らずに、その欄のそばに書いて、最初の欄へ移る。 */
function filled(inside) {
  for (const name in failed) if (inside.contains(document.getElementById(idOf('failed', name)))) delete failed[name];  // 押し直したら、前にできなかった理由は、もう古い
  const needed = [...inside.querySelectorAll('[required]')];
  const empty = needed.filter(el => el.type === 'radio' ? !needed.some(other => other.name === el.name && other.checked) : !el.value.trim()).map(el => el.dataset.need);
  for (const el of needed) amiss.delete(el.dataset.need);
  if (!empty.length) return true;
  hush();
  for (const name of empty) amiss.add(name);
  draw();
  document.getElementById(idOf('in', empty[0]))?.focus();
  return false;
}
const form = (act, ...inside) => h('form', { class: 'lines-form', novalidate: true, on: { submit: event => { event.preventDefault(); if (!busy && filled(event.target)) act(); } } }, inside);

// ---------------------------------------------------------------------------
// 選ぶと、すぐに書く部品
// ---------------------------------------------------------------------------

/** 名前と説明を左に、部品を右に置く 1 行。id は、部品の id。狭い枠では、部品を下に置く。 */
const row = (id, title, what, control, ...below) => h('div', { class: 'setting' },
  h('div', null, h('p', { class: 'called', id: `${id}-name` }, title), what ? h('p', { class: 'soft', id: `${id}-what` }, what) : null),
  control, below);

const wishes = new Map();  // 部品の id → 選んだ値 { value }。書き終わるまで、前の値ではなく、こちらを見せる(続けて選んだときに、取り違えない)
const shown = (id, value) => wishes.has(id) ? wishes.get(id).value : value;
/** 部品で選んだ値をすぐに見せて、書く。 */
function choose(id, value, set, at = id, more = {}) {
  const wish = { value };
  wishes.set(id, wish);
  change(set, at, { ...more, id, stale: () => wishes.get(id) !== wish, settled: () => { if (wishes.get(id) === wish) wishes.delete(id); } });
  draw();
}

/** 1 つを選ぶメニュー。rows は [値, 名前, 説明]。names は、名前を書いた要素の id。what は、説明を書いた要素の id。 */
function menu(id, names, value, rows, pick, { off = false, what = null } = {}) {
  const button = h('button', { type: 'button', class: 'button opens', id, disabled: off, 'aria-disabled': busy ? 'true' : null, 'aria-haspopup': 'menu', 'aria-labelledby': `${names} ${id}`, 'aria-describedby': what, data: { same: id },
    on: { click: event => { if (busy) event.preventDefault(); }, keydown: event => { if (!busy && ['ArrowDown', 'ArrowUp'].includes(event.key)) { event.preventDefault(); box.showPopover({ source: button }); } } } },
  h('span', null, rows.find(([v]) => v === value)?.[1] ?? value), icon('down'));
  const items = rows.map(([v, name, what]) => h('button', { type: 'button', role: 'menuitemradio', 'aria-checked': String(v === value), tabindex: '-1', on: { click: () => { box.hidePopover(); if (v !== value || late) pick(v); } } },
    icon('check'), h('span', null, name, what ? h('span', { class: 'soft' }, what) : null)));
  const box = drop(button, 'menu single', items);
  box.setAttribute('role', 'menu');
  box.setAttribute('aria-labelledby', names);
  const close = () => box.hidePopover();
  box.addEventListener('toggle', event => {
    if (event.newState === 'open') {
      (items.find(item => item.getAttribute('aria-checked') === 'true') ?? items[0]).focus({ preventScroll: true });
      addEventListener('scroll', close, { once: true });  // ボタンから離れた所に残さない
      return;
    }
    removeEventListener('scroll', close);
    if (late) setTimeout(draw);
  });
  box.addEventListener('keydown', event => {
    const at = items.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }[event.key];
    if (event.key === 'Tab') close();
    if (to === undefined) return;
    event.preventDefault();
    items.at(to % items.length).focus();
  });
  return h('div', { class: 'part' }, button, box);
}

/** 使うか使わないかを、すぐに書くスイッチ。今の状態を、文字でも出す。 */
const flip = (id, name, on, set, [yes, no]) => h('button', { type: 'button', role: 'switch', class: 'switch', id, 'aria-checked': String(on), 'aria-disabled': busy ? 'true' : null, 'aria-label': name, data: { same: id }, on: { click: () => { if (!busy) set(!on); } } },
  h('span', null, on ? yes : no), h('span', { class: 'track' }));

/** 選んだ設定を書いて、結果を at(部品か節の名前)のそばに出す。ほかの所で変わっていたら、書かずに今の設定を出し直す。続けて選んだものは、順に書く。 */
let last = Promise.resolve();
const change = (set, at, more) => {
  const from = tab;
  hush();  // 消すのは、人が選んだとき。順番を待っていた分が、前の分のできなかった知らせを消さないように
  return last = last.then(() => save(set, at, from, more));
};
/** id は、選んだ部品。stale は、同じ部品で選び直したか(選び直したら、前に選んだ分は書かない)。sure は、公開されるものがあると見せた後で、「変える」を押したときだけ付ける。settled は、書き終わったか、書かないと決まったときに呼ぶ。 */
async function save(set, at, from, { done = set.everywhere === undefined ? '保存しました。' : '保存しました。AI への案内は、次に始めるセッションから効きます。', undo = null, id = at, stale = () => false, sure = false, settled = () => {} } = {}) {
  if (stale()) return;
  const report = (text, kind, back) => {
    if (notes[at]?.kind === 'bad' && notes[at].id !== id) return;  // 同じ行の、ほかの部品でできなかった知らせを残す
    tell(at, text, kind, back);
    notes[at].id = id;
  };
  const off = () => { if (tab !== from) away(); };
  if (busy) {
    settled();
    report('ほかの操作の途中だったので、書いていません。もう一度選んでください。', 'bad');
    draw();
    off();
    return;
  }
  const slow = setTimeout(() => { report('保存しています…', 'wait'); draw(); }, 400);
  try {
    if (set.submit && !sure) {
      const { told } = await send(set, false);
      if (told.length) {
        if (notes[at]?.kind === 'wait') delete notes[at];
        if (stale()) return;
        asking = { set, told };
        settled();
        draw();
        const first = main.querySelector('[data-same="asking yes"]');
        if (first) first.focus();
        else if (tab === from) hear('公開のしかたは、まだ変えていません。メニューを閉じると、変えるかを選べます。');
        else say('公開のしかたは、まだ変えていません。「自分の設定」タブで、変えるかを選んでください。');
        return;
      }
    }
    if (set.submit) asking = null;
    now = await send(set, true);
    if (set.everywhere === false) opened.add('project');
    if (set.folder?.path === typed.rule) typed.rule = '';
    report(done, 'done', undo);
  } catch (error) {
    if (set.submit || error.status === 409) asking = null;
    if (error.status === 409) now = await call('/api/settings').catch(() => now);
    report(error.status === 409 ? 'ほかの所で設定が変わっていたので、書かずに、今の設定を出し直しました。もう一度選んでください。' : error.message, 'bad');
  } finally {
    clearTimeout(slow);
    settled();
    draw();
    off();
  }
}

/** 読む画面を開く。枠の中には、読む画面を出せず、鍵を持つ窓も開けないので、サーバーに、いつものブラウザで開いてもらう。 */
const read = () => run('read', async () => {
  await call('/api/open', { method: 'POST' });
  tell('read', 'ブラウザで開いています。');
});

const options = (rows, value) => rows.map(([v, name]) => h('option', { value: v, selected: v === value }, name));
const label = url => now.names?.[url] ?? url;

// ---------------------------------------------------------------------------
// 知見の保存先(wiki のページを入れるリポジトリ)
// ---------------------------------------------------------------------------

const register = () => run('register', async () => {
  const first = !now.ready;
  const done = await ask({ do: 'register', wiki: typed.wiki ?? '', user: typed.user ?? '', yes: true });
  now = done;
  typed.wiki = '';
  about.delete(done.wiki);  // 描き直すときに確かめる
  if (first) raised = done.empty;  // 続けて、最初の中身を入れる
  unfold();
  tell(first ? 'top' : 'register', [first ? 'つながりました。' : '保存先に追加しました。', done.empty ? '次に、最初の中身を入れてください。' : '', ...done.told.map(line => `${line}。`)].join(''));
});

/** 1 つの wiki の様子を、裏で確かめる。確かめている間は、前の様子を出しておく。 */
async function look(url) {
  if (!about.has(url)) about.set(url, {});
  try {
    about.set(url, { state: await ask({ do: 'wiki', wiki: url }) });
  } catch (error) {
    about.set(url, { failed: error.message });
  }
  draw();
}

/** wiki を変える操作。返事に、変わった後の様子が入っている。できて、押したボタンが無くなったら、next へ移る。 */
const act = (name, url, asked, text, next) => run(name, async () => {
  let state;
  try {
    state = await ask({ ...asked, wiki: url, yes: true });
  } catch (error) {
    look(url);  // この PC にだけ残ったか、ほかの人が決まりを変えたか。今の様子を出し直す
    throw error;
  }
  about.set(url, { state });
  tell(name, [text, ...state.told.map(line => `${line}。`)].join(''));
}, next && `[data-same="${CSS.escape(next)}"]`);

const urlForm = first => form(register,
  field('wiki', 'ページのリポジトリの URL', first ? '知見の保存先です。これから、作業で得た記録(コマンドの出力など)を、ここへ送るようになります。' : '追加した後、使う所を「フォルダごとの設定」か「プロジェクトで使う」で選びます。選んだ所と、この保存先を使う設定がもうあるプロジェクトでは、作業で得た記録(コマンドの出力など)を、ここへ送るようになります。', { inputmode: 'url', placeholder: 'https://github.com/<持ち主>/<名前>', required: true }),
  first ? field('user', 'GitHub のユーザー名', 'wiki の履歴に残る名前です。gh にログインしていれば、空のままで構いません。') : null,
  button('register', first ? 'つないで始める' : '保存先に追加する', 'つないでいます…', null, first ? null : { class: 'button calm' }), trouble('register'));

/** 登録から外す。1 回目は、どうなるかを見せるだけ。 */
const askLeave = url => run(`remove ${url}`, async () => { leaving = await ask({ do: 'remove', wiki: url }); }, '.leaving');
const leave = ({ wiki, seen }, erase) => run(`${erase ? 'erase' : 'leave'} ${wiki}`, async () => {
  const { stuck, ...done } = await ask({ do: 'remove', wiki, seen, erase, yes: true }).finally(() => { leaving = null; });  // できなくても、見せた分はもう古い
  now = done;
  about.delete(wiki);
  if (place && [place.wiki, place.now.wiki].includes(wiki)) place = null;
  tell(now.ready ? 'stores' : 'top', ['保存先を外しました。', stuck.length ? `この PC にある写しのうち、${stuck.join('、')} は、ほかのプログラムが使っていて消せませんでした。害はありません。` : ''].join(''));
});

const leaveForm = url => leaving?.wiki === url ? h('div', { class: 'band asking leaving', id: 'leaving', role: 'group', 'aria-label': 'この保存先を外す', tabindex: '-1' }, icon('caution'),
  h('div', { class: 'says' }, h('p', null, 'この保存先を外すと、この PC では読み書きしなくなります。'), h('ul', { class: 'points' }, leaving.told.map(line => h('li', null, `${line}。`)))),
  h('p', { class: 'choose' }, leaving.left
    ? [button(`leave ${url}`, '外して、残しておく', '外しています…', () => leave(leaving, false), { class: 'small' }), button(`erase ${url}`, '外して、残っている分も消す', '消しています…', () => leave(leaving, true), { class: 'small' })]
    : button(`leave ${url}`, '保存先を外す', '外しています…', () => leave(leaving, false), { class: 'small' }),
  h('button', { type: 'button', class: 'small', 'aria-disabled': busy ? 'true' : null, data: { same: `stay ${url}` }, on: { click: () => { if (busy) return; leaving = null; draw(); main.querySelector(`[data-same="remove ${CSS.escape(url)}"]`)?.focus(); } } }, 'やめる'))) : null;
const leaveButton = url => leaving?.wiki === url ? null : button(`remove ${url}`, 'この保存先を外す', '確かめています…', () => askLeave(url), { class: 'small' });

const some = (names, count) => `${names.join('、')}${count > names.length ? ` ほか ${count - names.length} ページ` : ''}`;

/** main の履歴が書き直されて、取り込みを止めている。何が無くなるかを見せて、人が決める。 */
function rewrittenForm(url, { mark, empty, lost, gone, gone_count, changed, changed_count, waiting }) {
  const name = `history ${url}`;
  return [
    h('div', { class: 'band' }, icon('caution'), h('div', { class: 'says' },
      h('p', null, 'リポジトリの main の履歴が、書き直されています。取り込まずに止めてあり、読めるのは、この PC にある前の分だけです。書くのも止めてあります。'),
      h('p', null, '管理する人がわざと書き直したのかを、確かめてください。心当たりが無ければ、合わせずに、管理する人に伝えてください。'))),
    h('p', null, '新しい履歴に合わせると、この PC の写しは次のように変わります。'),
    h('ul', { class: 'points' },
      empty ? h('li', null, 'リポジトリは空になっています。最初の中身を入れるところから始めます') : null,
      lost === null ? h('li', null, '何が無くなるかは、この PC の写しからは分かりません') : h('li', null, `無くなるコミット: ${lost} 件`),
      gone_count ? h('li', null, `消えるページ: ${some(gone, gone_count)}`) : null,
      changed_count ? h('li', null, `前の文章に戻るか、文章が変わるページ: ${some(changed, changed_count)}`) : null,
      lost !== null && !gone_count && !changed_count ? h('li', null, 'ページの文章は、変わりません') : null,
      waiting ? h('li', null, `この PC に残っている書き込みと書きかけ: ${waiting} 件。合わせた後のページに当て直します。合わない文章は、下書きに戻ります。ページが無くなった「確かめた記録」だけの分は、入りません`) : null),
    h('p', null, button(name, '管理する人に確かめた。新しい履歴に合わせる', '合わせています…', () => act(name, url, { do: 'history', mark }, '新しい履歴に合わせました。'))),
  ];
}

/** wiki の名前と、様子を読めたか。どちらのタブにも出す。beside は、名前の右に置くボタン。 */
function top(url, i, beside = null) {
  const { state, failed: why } = about.get(url) ?? {};
  return [
    h('div', { class: 'head' }, h('p', { class: 'place', tabindex: '-1', id: idOf('place', url) }, label(url), now.wikis.length > 1 && !i ? h('span', { class: 'soft' }, 'ふだんの保存先') : null), beside),
    !state && !why ? h('p', { class: 'soft' }, '様子を確かめています…') : null,
    why ? h('p', { class: 'band' }, icon('caution'), h('span', { class: 'says' }, titled(why))) : null,
    state?.problem ? h('p', { class: 'band quiet' }, icon('caution'), h('span', { class: 'says' }, `最新を取り込めないので、手元の分で見せています(${state.problem})。`)) : null,
    why || state?.problem ? h('p', null, h('button', { type: 'button', class: 'small', data: { same: `again ${url}` }, on: { click: () => { about.set(url, {}); draw(); look(url); } } }, 'もう一度確かめる')) : null,
    state?.waiting ? h('p', { class: 'band quiet' }, icon('caution'), h('span', { class: 'says' }, '最初の中身か scope を、まだ公開できていません。この PC に残してあり、次に wiki を使うときに、もう一度出します。続くときは、このリポジトリに書き込む権限があるかを確かめてください。')) : null,
  ];
}

function oneWiki(url, i) {
  const { state, failed: why } = about.get(url) ?? {};
  const init = `init ${url}`;
  return h('li', null,
    top(url, i, leaveButton(url)),
    state?.public ? h('p', { class: 'band' }, icon('caution'), h('span', { class: 'says' }, state.public)) : null,
    state?.rewritten ? rewrittenForm(url, state.rewritten) : null, trouble(`history ${url}`),
    state && !state.started && !state.rewritten ? [h('p', null, 'このリポジトリは、まだ空です。最初の中身(目次と、common のフォルダ)を入れると、書き始められます。'),
      form(() => act(init, url, { do: 'init', confirm_by: typed[init] ?? '' }, '最初の中身を入れました。'),
        radios(init, CONFIRM, now.choices.confirm_by, typed[init] ?? '', value => { typed[init] = value; }, '書いたばかりのページは「下書き」です。どうなったら「確定」にするかを決めます(後から変えられます)。', true),
        button(init, '最初の中身を入れる', '入れています…'))] : null,
    trouble(init), failed[init] && state?.rules ? h('p', null, h('button', { type: 'button', class: 'small', on: { click: () => show('admin') } }, '「管理者」タブで条件を選ぶ')) : null,
    state?.started ? h('p', { class: 'soft' }, `scope: ${state.scopes.join('、')}`) : null,
    state?.started && state.rules ? h('p', { class: 'soft' }, `確定の条件: ${now.choices.confirm_by.find(([v]) => v === state.rules.confirm_by)?.[1]}、${state.rules.min_verifications} 人${state.rewritten ? '' : '(変えるのは「管理者」タブ)'}`) : null,
    leaveForm(url), ['remove', 'leave', 'erase'].map(name => trouble(`${name} ${url}`)));
}

// ---------------------------------------------------------------------------
// 管理者のタブ: wiki の決まりと scope(この wiki を使う全員に効く)。変えられる人を決めるのは、リポジトリの権限とブランチの保護で、この画面ではない
// ---------------------------------------------------------------------------

function wikiRules(url, i) {
  const { state } = about.get(url) ?? {};
  return h('li', null, top(url, i),
    !state ? null
      : state.rewritten ? h('p', null, 'main の履歴が書き直されているので、ここは変えられません。先に「自分の設定」タブで確かめてください。')
      : [!state.started && !state.rules ? h('p', null, 'このリポジトリは、まだ空です。「自分の設定」タブで最初の中身を入れると、変えられます。') : null,
        state.rules ? [confirmForm(url, state.rules), policyForm(url, state)] : state.started ? h('p', null, '今の決まりを読めないので、確定の条件と方針は変えられません。') : null,
        state.started ? scopeForm(url) : null]);
}

/** scope を足す。公開されて、この wiki を使う全員の選択肢に出る。 */
function scopeForm(url) {
  const scope = `scope ${url}`;
  return h('details', { open: opened.has(scope), on: { toggle: event => { opened[event.target.open ? 'add' : 'delete'](scope); } } }, h('summary', { data: { same: `open ${scope}` } }, 'scope を足す'),
    h('p', { class: 'soft' }, 'scope は、知見が通じる範囲です。common は、だれにでも当てはまるもの。ほかは、プロジェクトごとに 1 つ足せます(足さずに、common だけでも使えます)。'),
    form(() => act(scope, url, { do: 'scope', name: typed[`name ${url}`] ?? '', description: typed[`what ${url}`] ?? '' }, 'scope を足しました。').then(done => {
      if (!done) return;
      typed[`name ${url}`] = typed[`what ${url}`] = '';
      draw();
      const [at, first] = [document.activeElement, document.getElementById(idOf('in', `name ${url}`))];
      if (first?.form.contains(at)) first.focus({ preventScroll: !at.matches(':focus-visible') });  // 待つ間にほかへ移った人は、引き戻さない
    }),
    field(`name ${url}`, '足す scope の名前', '英小文字・数字・ハイフン。wiki を読める人全員に見えます。', { required: true }), field(`what ${url}`, '説明(1 行)', null, { required: true, maxlength: 200 }),
    button(scope, 'scope を足す', '足しています…', null, { class: 'button calm' }), trouble(scope)));
}

const CONFIRM = 'ページが確定になる条件';
const CONFIG = 'wiki.config.json';
const drafts = {};  // 書きかけの条件と方針。mark は、書き始めたときに見ていた中身の印

function confirmForm(url, rules) {
  const name = `confirm ${url}`;
  const mine = () => drafts[name] ?? rules;  // 選んでも描き直さないので、使うときに読む
  const pick = part => { drafts[name] = { confirm_by: mine().confirm_by, min_verifications: mine().min_verifications, mark: drafts[name]?.mark ?? rules.marks[CONFIG] ?? '', ...part }; };  // 印は、選び始めたときのもの
  const missed = failed[`init ${url}`] && !rules.marks[CONFIG];  // 最初の中身だけが入って、条件を書けていない。今の値と同じものを選んでも、書けるようにする
  const counts = [...new Set([1, 2, 3, rules.min_verifications])].sort((a, b) => a - b);
  return form(() => {
    const { confirm_by, min_verifications, mark = '' } = mine();
    if (!missed && confirm_by === rules.confirm_by && min_verifications === rules.min_verifications) {
      hush();
      tell(name, '今の条件と同じなので、何も変えていません。');
      draw();
      return;
    }
    act(name, url, { do: 'confirm', confirm_by, min_verifications, mark }, '確定の条件を変えました。この wiki を使う全員に効きます。', name).then(done => {
      if (done) delete failed[`init ${url}`];  // 最初の中身を入れたときに書けなかった知らせは、もう古い
      delete drafts[name];  // できなかったときも、今の条件を出し直す
      draw();
    });
  },
  radios(name, CONFIRM, now.choices.confirm_by, mine().confirm_by, value => pick({ confirm_by: value })),
  picker(`count ${url}`, '確定に要る、確かめた人の数', counts.map(n => [String(n), `${n} 人`]), String(mine().min_verifications), value => pick({ min_verifications: Number(value) }), '同じ人が何度確かめても、1 人と数えます。'),
  button(name, '確定の条件を変える', '変えています…', null, { class: 'button calm' }), trouble(name));
}

/** 方針の要点(見出しでない、初めの行)。 */
const gist = text => text.split('\n').map(line => line.replace(/^[\s>*+-]+/, '')).filter(line => line && !line.startsWith('#')).slice(0, 2).join(' / ');

function policyForm(url, { rules, scopes }) {
  const name = `policy ${url}`;
  const written = Object.entries(rules.policies);
  const scope = scopes.includes(typed[name]) ? typed[name] : written[0]?.[0] ?? 'common';
  const key = `${name} ${scope}`;
  const [there, mark] = [rules.policies[scope] ?? '', rules.marks[`rules/${scope}.md`] ?? ''];
  const mine = drafts[key];
  const beaten = mine && mine.mark !== mark;  // 書いている間に、ほかの人が変えた。今の中身を見せてから、入れ替えてもらう
  return [
    written.length ? [h('p', null, '書くことと書かないこと'), h('ul', null, written.map(([s, text]) => h('li', null, `${s}: ${gist(text)}`)))] : null,
    rules.problems.map(line => h('p', { class: 'band quiet' }, icon('caution'), h('span', { class: 'says' }, line))),
    h('details', { open: opened.has(name), on: { toggle: event => { opened[event.target.open ? 'add' : 'delete'](name); } } }, h('summary', { data: { same: `open ${name}` } }, '書くことと書かないことを決める(任意)'),
      h('p', { class: 'soft' }, '決めなくても使えます。決めると、AI は「書かないこと」に当たる知見を書かなくなります。この wiki を使う全員に効きます。'),
      form(() => {
        const sent = drafts[key]?.text ?? there;  // 打っても描き直さないので、送るときの下書きを読む
        act(name, url, { do: 'policy', name: scope, text: sent, mark: beaten ? mark : drafts[key]?.mark ?? mark }, '保存しました。この wiki を使う全員に効きます。').then(done => {
          if (!done) return;
          if ((drafts[key]?.text ?? sent) === sent) delete drafts[key];
          else drafts[key].mark = about.get(url)?.state?.rules?.marks[`rules/${scope}.md`] ?? '';  // 送った後に打った続きは残す
          draw();
        });
      },
      scopes.length > 1 ? picker(name, 'どのページのことか', scopes.map(s => [s, s === 'common' ? 'すべてのページ(common)' : `${s} に置くページ`]), scope, value => { typed[name] = value; draw(); }) : null,
      beaten ? [h('p', { class: 'band' }, icon('caution'), h('span', { class: 'says' }, '書いている間に、ほかの人が変えました。今の中身は次のとおりです。保存すると、下の欄の文章と入れ替わります。')),
        h('pre', { class: 'record', id: idOf('now', key), tabindex: '0', 'aria-label': `${scope} の今の中身` }, h('code', null, there || '(消されました)'))] : null,
      h('div', { class: 'item' }, h('label', { for: idOf('in', key) }, '書くことと、書かないこと'),
        h('textarea', { id: idOf('in', key), rows: 8, maxlength: 4000, value: mine?.text ?? there, 'aria-describedby': idOf('what', key), data: { same: `in-${key}` }, on: { input: event => {
          drafts[key] = { mark, ...drafts[key], text: event.target.value };
          typed[name] = scope;  // ほかの scope に方針が増えても、書いている欄を替えない
        } } }),
        h('p', { class: 'soft', id: idOf('what', key) }, '4000 文字まで。全部消して保存すると、方針が無くなります。')),
      button(name, '保存する', '保存しています…', null, { class: 'button calm' }), trouble(name))),
  ];
}
const opened = new Set();  // 開いてある折り畳み
/** フォルダとプロジェクトの設定は、要る人にだけ、開いて見せる。 */
const unfold = () => {
  if (!now.ready) return;
  if (!now.everywhere) opened.add('project');
  if (now.folders.length || now.wikis.length > 1) opened.add('folders');
};
const fold = (name, title, ...inside) => h('details', { open: opened.has(name), on: { toggle: event => { opened[event.target.open ? 'add' : 'delete'](name); } } }, h('summary', { data: { same: `open ${name}` } }, title), inside);

// ---------------------------------------------------------------------------
// プロジェクトで使う
// ---------------------------------------------------------------------------

const findProject = () => run('find', async () => {
  place = null;
  const found = await ask({ do: 'project', folder: typed.folder ?? '' });
  place = { folder: found.folder, now: found, wiki: found.foreign ? '' : found.wiki || now.wikis[0], scope: found.foreign ? '' : found.scope, write: found.write, changed: null };
  hear(found.exists ? 'もう設定があります。' : 'まだ設定がありません。');
});
const project = yes => run(yes ? 'write' : 'preview', async () => {
  const done = await ask({ do: 'project', folder: place.folder, wiki: place.wiki, scope: place.scope, write: place.write, yes });
  if (!yes) {
    place = { ...place, changed: done.changed, exposed: done.exposed };
    return '';
  }
  place = { ...place, now: done, changed: null, exposed: '', wrote: true };
  return 'プロジェクトの設定を書きました。変わったファイルをコミットすると、ほかの人にも同じ設定が効きます。';
}, yes ? '.wrote' : '[data-same="write"]');

function projectForm() {
  const pick = (key, title, rows, hint) => h('div', { class: 'item' }, h('label', { for: `project-${key}` }, title),
    h('select', { id: `project-${key}`, disabled: !!busy, 'aria-describedby': hint ? `project-${key}-what` : null, data: { same: `project-${key}` }, on: { change: event => { place[key] = event.target.value; if (key === 'wiki') place.scope = ''; place.changed = null; place.wrote = false; draw(); } } }, options(rows, place[key])),
    hint ? h('p', { class: 'soft', id: `project-${key}-what` }, hint) : null);
  const state = about.get(place.wiki)?.state;
  const scopes = [...new Set([...(state?.scopes ?? []), place.scope, place.wiki === place.now.wiki ? place.now.scope : ''])].filter(s => s && s !== 'common');
  return h('div', { class: 'project' },
    h('p', { class: 'place' }, place.folder),
    h('p', { class: 'soft' }, place.now.exists ? 'もう設定があります。' : 'まだ設定がありません。', place.now.problem ? `今の設定は使えません(${place.now.problem})。` : null, place.now.notes.map(line => `${line}。`)),
    place.now.foreign ? h('p', { class: 'band' }, icon('caution'), h('span', { class: 'says' }, `今の設定の保存先(${place.now.wiki})は、この PC に登録していません。使ってよいリポジトリなら、上の「別の保存先を追加する」で登録してから、もう一度「今の設定を見る」を押してください。下で別の保存先を選ぶと、このプロジェクトを使う全員の設定が替わります。`)) : null,
    now.wikis.length > 1 || place.now.foreign ? pick('wiki', '保存先', [...(place.wiki ? [] : [['', '選んでください']]), ...now.wikis.map(u => [u, label(u)])]) : h('p', null, `保存先: ${label(place.wiki)}`),
    state?.started ? [
      pick('scope', 'scope', [['', '決めない(common だけを使う)'], ...scopes.map(s => [s, s])], 'このプロジェクトの中でだけ成り立つ知見を、分けて置く所。無ければ、「管理者」タブで足せます。'),
      pick('write', '新しいページの書き方', [['', '決めない'], ...now.choices.write], '書き方を自分で決めていない人にだけ、使われます。'),
      place.changed && place.exposed ? h('p', { class: 'band' }, icon('caution'), h('span', { class: 'says' }, place.exposed)) : null,
      place.changed ? h('div', { class: 'changes' }, place.changed.length ? [h('p', null, '次のファイルを書きます。'), h('ul', null, place.changed.map(line => h('li', null, line)))] : h('p', null, '今の設定と同じなので、書くものはありません。')) : null,
      place.wrote ? h('p', { class: 'band quiet wrote', id: 'wrote', tabindex: '-1' }, '書きました。変わったファイルをコミットすると、ほかの人にも同じ設定が効きます。') : null,
      h('p', { class: 'buttons' }, place.changed?.length ? button('write', 'このとおりに書く', '書いています…', () => project(true), { class: 'button main' }) : button('preview', '書くファイルを見る', '確かめています…', () => project(false)))]
      : !place.wiki ? null : h('p', { class: 'soft' }, state ? '上の「知見の保存先」で、先に最初の中身を入れてください。' : '保存先の様子を確かめられると、続けられます。'),
    trouble('preview'), trouble('write'));
}

// ---------------------------------------------------------------------------
// 選ぶと、すぐに書く設定
// ---------------------------------------------------------------------------

/** 説明には、いま選んでいるものの意味を出す。ほかの選択肢の意味は、メニューの中に出る。 */
function choice(name, title, value, set, rows = now.choices[name], ...below) {
  const id = `set-${name}`;
  const at = shown(id, value);
  return row(id, title, [rows.find(([v]) => v === at)?.[2], name === 'everywhere' && at === 'on' ? '(セッションの初めに、プラグインが、AI に短い案内を渡します)' : null],
    menu(id, `${id}-name`, at, rows, picked => choose(id, picked, set(picked)), { what: `${id}-what` }), below, note(id));
}

function folder(rule) {
  const { path } = rule;
  const { wiki, write } = rule.above;
  const id = idOf('folder', path);
  const usual = (name, above) => (above ? `上のフォルダと同じ(${above})` : `ふだんの${name}`);
  const pick = (key, name, rows) => h('div', { class: 'pair' }, h('span', { id: `${id}-${key}-name` }, name),
    menu(`${id}-${key}`, `${id} ${id}-${key}-name`, shown(`${id}-${key}`, rule[key] ?? ''), rows, value => choose(`${id}-${key}`, value, { folder: { path, [key]: value } }, id), { off: !rule.used }));
  return h('li', null, h('div', { class: 'head' }, h('p', { class: 'place', id, tabindex: '-1' }, path),
    flip(`${id}-used`, `${path} で wiki を使う`, shown(`${id}-used`, rule.used), on => choose(`${id}-used`, on, { folder: { path, off: !on } }, id), ['使う', '使わない'])),
  h('div', { class: 'set' },
    now.wikis.length > 1 || rule.wiki ? pick('wiki', '保存先', [['', usual('保存先', wiki && label(wiki))], ...now.wikis.map(u => [u, label(u)])]) : null,
    pick('write', '書き方', [['', usual('書き方', now.choices.write.find(([v]) => v === write)?.[1])], ...now.choices.write]),
    h('button', { type: 'button', class: 'small', 'aria-label': `${path} の設定を消す`, on: { click: () => change({ forget: path }, 'folders', { done: `${path} の設定を消しました。`, undo: () => change({ folder: rule }, 'folders', { done: '元に戻しました。' }) }) } }, '消す')),
  note(id));
}

/** 入力済みに見えないように、例だと分かる形にする。 */
const example = () => now.home.includes('\\') ? '例: C:\\work\\my-app' : '例: /home/me/my-app';

const putIcon = put => run('icon', async () => {
  now = await ask({ do: 'icon', put, yes: true });
  tell('icon', put ? 'アイコンを置きました。' : 'アイコンを消しました。');
});

// ---------------------------------------------------------------------------
// 画面
// ---------------------------------------------------------------------------

const begin = () => [
  h('h1', { tabindex: '-1' }, 'LLM Wiki を使い始める'),
  h('p', { class: 'soft' }, 'AI が作業の中で確かめた知見を、この wiki に溜めます。この PC で 1 回だけ設定します。'),
  note('top'),
  now.problem ? h('p', { class: 'band' }, icon('caution'), h('span', { class: 'says' }, `今の設定を読めないので、作り直します(元の中身は、名前を変えて残します)。${now.problem}`)) : null,
  urlForm(true),
];

const TABS = [['mine', '自分の設定'], ['admin', '管理者']];
const show = name => { tab = name; hush(); raised = troubled(); draw(); document.getElementById(`tab-${name}`).focus(); };
/** 左右のキーと Home・End で移る。Tab キーで止まるのは、開いているタブだけ。 */
const turn = event => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;  // Alt+← は、ブラウザの「戻る」
  const at = TABS.findIndex(([name]) => name === tab);
  const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: -1 }[event.key];
  if (to === undefined) return;
  event.preventDefault();
  show(TABS.at(to % TABS.length)[0]);
};

const usual = () => [
  h('div', { class: 'head' }, h('h1', { tabindex: '-1' }, 'LLM Wiki の設定'), framed ? button('read', [icon('out'), 'wiki をブラウザで開く'], '開いています…', read) : h('a', { class: 'button', href: '/', data: { same: 'read' } }, 'wiki を開く')), trouble('read'), note('top'),
  h('div', { class: 'tabs', role: 'tablist', 'aria-label': '設定の種類', on: { keydown: turn } }, TABS.map(([name, text]) => h('button', { type: 'button', role: 'tab', id: `tab-${name}`, 'aria-selected': String(name === tab), 'aria-controls': 'panel', tabindex: name === tab ? '0' : '-1', data: { same: `tab-${name}` }, on: { click: () => show(name) } }, text))),
  h('div', { id: 'panel', role: 'tabpanel', 'aria-labelledby': `tab-${tab}` }, tab === 'admin' ? forAll() : forMe()),
];

/** 管理者のタブ。 */
const forAll = () => [
  h('p', null, '変えると、その wiki を使う全員に効きます。wiki を管理する人が変えてください。'),
  h('p', { class: 'soft' }, '確定の条件と方針を変えられる人を絞るには、リポジトリの rules ブランチを保護します。手順は README にあります。'),
  h('ul', { class: 'folders' }, now.wikis.map(wikiRules)),
];

/** 確かめる枠は、答えると無くなるので、元の選ぶ欄へ戻す。枠のボタンはこちらで選んであるので、キーかマウスかは、押した出来事で見分ける(キーなら detail が 0)。 */
const settle = (event, answer) => {
  if (!asking) return;  // 続けて 2 回押した
  const { set } = asking;
  asking = null;
  answer(set);
  if (landed) landed.byKey = event.detail === 0;
  onward(document.getElementById('set-submit'));
};

/** 人が手を打つまで、読むか書くかができない保存先があるか。 */
const troubled = () => now.wikis.some(url => {
  const { state, failed: why } = about.get(url) ?? {};
  return !!why || !!state && (!state.started || !!state.rewritten || !!state.problem || state.waiting);
});

/** ためてあった書き込みが公開されるときに、変えてよいかを、選んだ所で確かめる。 */
const publishing = () => asking ? h('div', { class: 'band asking', role: 'group', 'aria-labelledby': 'asking-what' }, icon('caution'), h('div', { class: 'says', id: 'asking-what' }, asking.told.map(line => h('p', null, `${line}。`)), h('p', null, '変えますか?')),
  h('p', { class: 'choose' }, h('button', { type: 'button', class: 'small', 'aria-describedby': 'asking-what', data: { same: 'asking yes' }, on: { click: event => settle(event, set => choose('set-submit', set.submit, set, 'set-submit', { sure: true })) } }, '変える'),
    h('button', { type: 'button', class: 'small', data: { same: 'asking no' }, on: { click: event => settle(event, draw) } }, 'やめる'))) : null;

const habits = () => [
  h('h2', null, 'AI の動き方'),
  h('p', { class: 'soft' }, '選ぶと、すぐに保存されます。'),
  h('div', { class: 'settings-list' }, choice('write', '新しいページの書き方', now.write, write => ({ write }), [...now.choices.mine, ...now.choices.write]),
  choice('everywhere', 'AI が自分から使う所', now.everywhere ? 'on' : 'off', value => ({ everywhere: value === 'on' })),
  choice('submit', 'いつ公開するか', now.submit, submit => ({ submit }), undefined, publishing())),
];

const stores = () => [
  h('h2', null, '知見の保存先'),
  h('p', { class: 'soft' }, 'AI が確かめた知見を読み書きする、Git リポジトリです。この画面の「wiki」は、ここに溜めたページのことです。'),
  note('stores'),
  h('ul', { class: 'folders' }, now.wikis.map(oneWiki)),
  now.wikis.length > 1 ? row('set-wiki', 'ふだんの保存先', 'フォルダやプロジェクトで、保存先を決めていないときに使います。選ぶと、すぐに保存されます。',
    menu('set-wiki', 'set-wiki-name', shown('set-wiki', now.wikis[0]), now.wikis.map(u => [u, label(u)]), url => choose('set-wiki', url, { wikis: [url, ...now.wikis.filter(u => u !== url)] }), { what: 'set-wiki-what' }), note('set-wiki')) : null,
  fold('add', '別の保存先を追加する',
    h('p', { class: 'soft' }, '公開用と非公開用のように、知見を分けて置きたいときだけ使います。1 つで足りるなら、要りません。'), urlForm(false)),
];

const forMe = () => [
  h('p', { class: 'soft' }, 'この PC の、あなたの設定です。'),
  raised ? [stores(), habits()] : [habits(), stores()],
  h('h2', null, 'フォルダやプロジェクトごとに変える'),
  h('p', { class: 'soft' }, now.everywhere ? 'ふつうは要りません。決めていない所では、上の設定が効きます。' : '今は、「プロジェクトで使う」で設定を置いた所でだけ、AI が自分から wiki を使います。'),
  fold('project', 'プロジェクトで使う',
    h('p', { class: 'soft' }, 'プロジェクトのフォルダに、設定のファイルを 1 つ(.llm-wiki.json)置きます。コミットすると、ほかの人にも同じ設定が効きます。知見をプロジェクトの scope に分けて置くときも、ここで決めます。'),
    form(findProject, field('folder', 'プロジェクトのフォルダ', null, { placeholder: example(), required: true }), button('find', '今の設定を見る', '見ています…', null, { class: 'button calm' }), trouble('find')),
    place ? projectForm() : null),
  fold('folders', 'フォルダごとの設定',
    h('p', { class: 'soft' }, 'そのフォルダと、その下だけ、wiki を使わないことにしたり、保存先や書き方を変えたりします。プロジェクトの設定より先に効きます。この PC だけに残り、フォルダには何も置きません。', now.folders.length ? '下の一覧の変更は、すぐに保存されます。' : null),
    now.folders.length ? h('ul', { class: 'folders' }, now.folders.map(folder)) : null,
    note('folders'),
    form(() => change({ folder: { path: typed.rule } }, 'rule', { done: 'フォルダを足しました。' }), field('rule', 'フォルダの場所', null, { placeholder: example(), required: true }), button('rule', 'フォルダを足す', '', null, { class: 'button calm' }), note('rule'))),
  now.icons.length ? [h('h2', null, 'すぐに開くアイコン'),
    h('div', { class: 'settings-list' }, row('icon', 'LLM Wiki のアイコン', now.icon ? `${now.icons.join('と')}に置いてあります。開くと、wiki がブラウザで出ます。` : `${now.icons.join('と')}に置くと、いつでもダブルクリックで wiki を開けます。`,
      button('icon', now.icon ? 'アイコンを消す' : 'アイコンを置く', now.icon ? '消しています…' : '置いています…', () => putIcon(!now.icon)), trouble('icon')))] : null,
];

/** 裏で確かめ終わったときにも作り直すので、打っている途中の変換と、文字の位置を壊さない。 */
function draw() {
  for (const url of now.wikis ?? []) if (!about.has(url)) look(url);  // ほかの所で足したものも
  if (composing || main.querySelector('[role="menu"]:popover-open')) {  // 開いているメニューも、閉じてから
    late = true;
    return;
  }
  late = false;
  const [at, from, to] = [document.activeElement, document.activeElement?.selectionStart, document.activeElement?.selectionEnd];
  document.title = now.ready ? 'LLM Wiki の設定' : 'LLM Wiki を使い始める';
  const inside = main.contains(at);
  if (!raised && now.ready && !at?.closest('#panel')) raised = troubled();  // 使っている途中では、並びを変えない。上げたら、タブを移るまで下げない
  const moved = landed?.el === at;
  const byKey = inside && (moved ? landed.byKey : at.matches(':focus-visible'));
  const near = inside && [at.id, at.closest('li')?.querySelector('.place')?.id];
  const heading = inside && [...main.querySelectorAll('h2')].findLast(h2 => h2 === at || h2.compareDocumentPosition(at) & Node.DOCUMENT_POSITION_FOLLOWING)?.textContent;
  landed = null;
  swap(main, now.ready ? usual() : begin());
  if (inside && document.activeElement === document.body) {  // 同じ働きのものが無い。同じ id、その wiki の名前、その節の見出し、画面の見出しの順に、残っている近い所へ
    const h1 = main.querySelector('h1');
    for (const next of [...near.map(id => id && document.getElementById(id)), [...main.querySelectorAll('h2')].find(h2 => h2.textContent === heading), h1]) {
      if (!next || document.activeElement !== document.body) continue;
      if (next.matches('h2')) next.tabIndex = -1;
      const same = next.id ? next.id === at.id : next.tagName === at.tagName && next.textContent === at.textContent;
      next.focus({ preventScroll: !byKey || same || next === h1 });
      if (!same || moved) landed = { el: next, byKey };
    }
  }
  const again = document.activeElement;
  if (from != null && again !== at && again?.id === at.id) again.setSelectionRange(from, to);
}
let landed = null;  // 選んでいたものが無くなって、こちらで移した所 { el, byKey }。byKey は、キーで使っていたか
/** こちらで移した所に、まだいる人だけを、次に使うものへ進める。画面を動かすのは、キーで使っている人だけ(マウスの人は、待つ間に下へ送っていることがある)。 */
const onward = next => { if (landed && document.activeElement === landed.el) next?.focus({ preventScroll: !landed.byKey }); };
let composing = false;
let late = false;  // 変換が終わるか、メニューが閉じたら、作り直す
main.addEventListener('compositionstart', () => { composing = true; });
main.addEventListener('compositionend', () => {
  composing = false;
  if (late) setTimeout(draw);  // 決まった文字が入った後で
});

async function start() {
  await enter();
  try {
    now = await call('/api/settings');
  } catch (error) {
    fill(main, h('h1', null, 'LLM Wiki の設定'), h('p', { class: 'band', role: 'alert' }, icon('caution'), error.message),
      error.status === 401 ? h('p', null, framed ? 'この枠を閉じて、/wiki-settings と打つと、開き直せます。' : '/wiki-settings と打つか、「LLM Wiki」のアイコンから wiki を開いて「表示とキー」を押すと、開き直せます。') : null);
    return;
  }
  unfold();
  draw();
}

// 開いたままの画面に、新しい切符の付いた URL が来たとき(コマンドをもう一度打ったか、URL を貼った)。`#` から後ろが変わるだけでは、読み込みが起きない。
// 打っている途中の文章を失わないように、読み直さず、鍵だけを替える
addEventListener('hashchange', () => {
  if (!location.hash.startsWith('#ticket=')) return;
  for (const name in failed) delete failed[name];                          // 前の鍵でできなかった知らせは、もう古い
  for (const [url, { failed: why }] of about) if (why) about.delete(url);  // 描き直すときに、もう一度確かめる
  start();
});

start();

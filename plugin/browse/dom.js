// 要素の組み立てと、どの画面でも使う小さな道具。
// wiki の中身は、だれが書いたか分からない入力として扱う。HTML の文字列は作らず、いつも文字として入れる。

const ATTRS = new Set(['role', 'type', 'name', 'for', 'title', 'id', 'open', 'hidden', 'disabled', 'tabindex', 'placeholder', 'autocomplete', 'autocapitalize', 'autofocus', 'spellcheck', 'min', 'max', 'step', 'rel', 'target',
  'colspan', 'rowspan', 'scope', 'headers', 'lang', 'start', 'popover', 'inputmode', 'enterkeyhint', 'datetime', 'closedby', 'inert', 'maxlength', 'width', 'height', 'download', 'action', 'required', 'rows', 'novalidate']);

const VERBATIM = new Set(['code', 'pre', 'kbd']);  // ブラウザの翻訳で、名前やコマンドを変えさせない

/** 要素を作る。props は、class・style(値の組)・data(値の組)・on(出来事の組)・href・aria-* と、上の属性だけ。 */
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (VERBATIM.has(tag)) el.translate = false;
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value == null || (value === false && !key.startsWith('aria-'))) continue;
    if (key === 'class') el.className = value;
    else if (key === 'style') for (const [name, v] of Object.entries(value)) el.style.setProperty(name, v);
    else if (key === 'data') Object.assign(el.dataset, value);
    else if (key === 'on') for (const [name, act] of Object.entries(value)) el.addEventListener(name, act);
    else if (key === 'value' || key === 'checked' || key === 'selected') el[key] = value;
    else if (key === 'href') el.setAttribute('href', safe(value));
    else if (key === 'link') outside(el, value);
    else if (ATTRS.has(key) || key.startsWith('aria-')) el.setAttribute(key, value === true && !key.startsWith('aria-') ? '' : value);
    else throw new Error(`使わない属性: ${key}`);
  }
  put(el, children);
  return el;
}

/** 子を足す。空の値は飛ばし、入れ子の一覧は平らにする。 */
export function put(el, ...children) {
  el.append(...children.flat(Infinity).filter(c => c != null && c !== false && c !== ''));
  return el;
}

export const fill = (el, ...children) => (el.replaceChildren(), put(el, ...children));

const same = el => el.dataset.same ?? el.getAttribute('aria-label') ?? el.textContent;
/** 中身を作り直す。押したボタンごと作り直しても、同じ働きのもの(data-same か、名前が同じもの)を選んだままにする。無くなっていたら other へ(キーで動かしている人が、画面の先頭からやり直しになるので)。 */
export function swap(el, children, other) {
  const at = el.contains(document.activeElement) ? document.activeElement : null;
  const [name, byKey] = [at && same(at), at?.matches(':focus-visible')];
  fill(el, children);
  if (!at || at === el) return;
  const again = [...el.querySelectorAll('a, button, input, select, textarea, summary')].find(found => same(found) === name && found.checkVisibility());
  if (again) again.focus({ preventScroll: true });
  else if (byKey) other?.focus();  // 指やマウスで押したときは、動かさない(打つ欄を選ぶと、キーボードが出てくる)
}

/** 開いてよい行き先だけを通す。ブラウザが読み替えた後(`/\evil.test` は、よその場所になる)で決める。 */
export function where(url) {
  let found;
  try {
    found = new URL(url, location.origin);
  } catch {
    return null;
  }
  if (!['http:', 'https:', 'mailto:'].includes(found.protocol) || found.username || found.password) return null;
  return found.origin === location.origin ? { inside: found.pathname + found.search + found.hash } : { outside: found.href, host: found.host || found.pathname };
}

const safe = url => url.startsWith('#') ? url : where(url)?.inside ?? '#';

/** この画面の外へのリンク。行き先が分かるように、場所の名前も出す。 */
function outside(el, url) {
  const found = where(url)?.outside;
  if (!found) return;
  el.setAttribute('href', found);
  el.setAttribute('target', '_blank');
  el.setAttribute('rel', 'noopener noreferrer');
}

export function svg(tag, attrs, ...children) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs ?? {})) el.setAttribute(key, value);
  el.append(...children);
  return el;
}

// 印。20×20 の升目に、太さ 1.6 の線で描く
const ICONS = {
  send: 'M17 3 8.6 11.4M17 3l-5 14-3.4-5.6L3 8Z',
  side: 'M3 4h14v12H3ZM7.6 4v12',
  aside: 'M3 4h14v12H3ZM12.4 4v12',
  home: 'M3 9.5 10 3.5l7 6M5 8.2V16.5h10V8.2M8.3 16.5v-4.3h3.4v4.3',
  search: 'M8.7 14.4a5.7 5.7 0 1 0 0-11.4 5.7 5.7 0 0 0 0 11.4ZM13 13l4 4',
  list: 'M3 5h14M3 10h14M3 15h14M7 5v10',
  map: 'M4.9 8.4a2.1 2.1 0 1 0 0-4.2 2.1 2.1 0 0 0 0 4.2ZM15.4 6.8a2.1 2.1 0 1 0 0-4.2 2.1 2.1 0 0 0 0 4.2ZM10.8 17.4a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2ZM7 6l6.3-1M6.1 8l3.2 4.7M14.6 6.7l-2.9 5.6',
  kind: 'M10 2.8 13.6 8.8H6.4ZM3.4 11.6h5v5h-5ZM14.1 16.8a2.7 2.7 0 1 0 0-5.4 2.7 2.7 0 0 0 0 5.4Z',
  tag: 'M3.2 3.2h6l7.6 7.6-6 6-7.6-7.6ZM6.6 6.6h.01',
  care: 'M12.6 3.3a4.4 4.4 0 0 0-3.9 6L3.4 14.6l2 2 5.3-5.3a4.4 4.4 0 0 0 5.9-5.2l-2.6 2.6-2.4-.7-.7-2.4 2.6-2.6Z',
  changes: 'M10 5.8V10l2.8 1.8M3.4 10a6.6 6.6 0 1 0 2.2-4.9L3.6 7M3.6 3.4V7h3.6',
  mark: 'M5.5 3h9v14L10 13.4 5.5 17Z',
  out: 'M8 4H4v12h12v-4M11 3.5h5.5V9M16.2 3.8 9.4 10.6',
  copy: 'M7 7h9v9.5H7ZM13 7V3.5H4V13h3',
  check: 'm4 10.6 3.9 3.9L16 6',
  close: 'm5 5 10 10M15 5 5 15',
  right: 'm7.5 4.5 5.5 5.5-5.5 5.5',
  down: 'm4.5 7.5 5.5 5.5 5.5-5.5',
  up: 'm4.5 12.5 5.5-5.5 5.5 5.5',
  left: 'M12.5 4.5 7 10l5.5 5.5',
  stop: 'M5.5 5.5h9v9h-9Z',
  link: 'M8.4 11.6a3 3 0 0 0 4.3 0l3-3a3 3 0 0 0-4.3-4.3l-1 1M11.6 8.4a3 3 0 0 0-4.3 0l-3 3a3 3 0 0 0 4.3 4.3l1-1',
  dial: 'M4 6h7M15 6h1M4 14h1M9 14h7M13 4v4M7 12v4',
  save: 'M10 3.5v9M6.4 9l3.6 3.6L13.6 9M3.5 16.5h13',
  sun: 'M10 13.4a3.4 3.4 0 1 0 0-6.8 3.4 3.4 0 0 0 0 6.8ZM10 2v1.8M10 16.2V18M2 10h1.8M16.2 10H18M4.3 4.3l1.3 1.3M14.4 14.4l1.3 1.3M4.3 15.7l1.3-1.3M14.4 5.6l1.3-1.3',
  moon: 'M16.4 12A6.8 6.8 0 0 1 8 3.6 6.8 6.8 0 1 0 16.4 12Z',
  beside: 'M3 4h14v12H3ZM10 4v12',
  dice: 'M4 4h12v12H4ZM7.3 7.3h.01M12.7 7.3h.01M10 10h.01M7.3 12.7h.01M12.7 12.7h.01',
  plus: 'M10 4v12M4 10h12',
  minus: 'M4 10h12',
  fit: 'M3.5 7.5v-4h4M12.5 3.5h4v4M16.5 12.5v4h-4M7.5 16.5h-4v-4',
  here: 'M10 17.5s5.4-5 5.4-9A5.4 5.4 0 0 0 4.6 8.5c0 4 5.4 9 5.4 9ZM10 10.2a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6Z',
  play: 'M6.5 4v12l9-6Z',
  pause: 'M7 4.5v11M13 4.5v11',
  caution: 'M10 3 17.8 16.5H2.2ZM10 8v4M10 14.2v.01',
  doc: 'M5 2.8h6.5L15 6.3v10.9H5ZM11.3 2.8v3.7H15M7.5 10h5M7.5 13h5',
  command: 'M3 4h14v12H3ZM6 8l2.4 2L6 12M10.5 12.5H14',
  file: 'M5 2.8h6.5L15 6.3v10.9H5ZM8.6 9.2 6.9 11l1.7 1.8M11.4 9.2l1.7 1.8-1.7 1.8',
  into: 'M12 4h4v12h-4M3 10h9M8.7 6.6 12 10l-3.3 3.4',
  away: 'M8 4H4v12h4M8 10h9M13.7 6.6 17 10l-3.3 3.4',
  filter: 'M3 4.5h14L11.8 11v5l-3.6-1.7V11Z',
  menu: 'M3 5.5h14M3 10h14M3 14.5h14',
  help: 'M7.4 7.4a2.7 2.7 0 1 1 3.7 2.5c-.8.3-1.1.8-1.1 1.7M10 14.4v.01M10 17.6a7.6 7.6 0 1 0 0-15.2 7.6 7.6 0 0 0 0 15.2Z',
  more: 'M4.8 10h.01M10 10h.01M15.2 10h.01',
  again: 'M16.4 8.2A6.7 6.7 0 1 0 16.6 12M16.6 4.4v3.9h-3.9',
};

export function icon(name, label) {
  const el = svg('svg', { viewBox: '0 0 20 20', class: `icon icon-${name}`, ...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' }) });
  el.append(svg('path', { d: ICONS[name] }));
  return el;
}

/** 絵だけのボタン。名前は、読み上げと、触れたとき・キーで選んだときの札の両方に使う。 */
export const tool = (name, label, act, props) => h('button', { type: 'button', class: 'tool', 'aria-label': label, ...props, on: { click: act, ...props?.on } }, icon(name));

/** button を押すと、すぐ下(下が狭ければ、上)に開く小窓。外を押すか Esc で閉じる。 */
export function drop(button, css, ...inside) {
  const box = h('div', { class: css, popover: 'auto' }, inside);
  button.popoverTargetElement = box;
  box.addEventListener('beforetoggle', event => {
    if (event.newState !== 'open') return;
    const at = button.getBoundingClientRect();
    const wide = document.documentElement.clientWidth;
    const [under, over] = [innerHeight - at.bottom - 12, at.top - 12];
    const up = under < 180 && over > under;  // 画面の下の端では、上に開く
    box.style.insetBlock = up ? `auto ${innerHeight - at.top + 4}px` : `${at.bottom + 4}px auto`;
    box.style.insetInline = at.left + at.right > wide ? `auto ${Math.max(8, wide - at.right)}px` : `${Math.max(8, at.left)}px auto`;
    box.style.maxBlockSize = `${Math.max(160, up ? over : under)}px`;
  });
  box.addEventListener('toggle', event => {
    const at = event.newState === 'open' && box.getBoundingClientRect();  // 幅は、開くまで分からない
    if (at && (at.left < 8 || at.right > document.documentElement.clientWidth - 8)) box.style.insetInline = at.left < 8 ? '8px auto' : 'auto 8px';
  });
  return box;
}

/** ボタンの名前と絵を替える(押すたびに働きの変わるもの)。 */
export function retool(el, name, label) {
  el.setAttribute('aria-label', label);
  el.replaceChildren(icon(name));
}

// ---------------------------------------------------------------------------
// 日付と数
// ---------------------------------------------------------------------------

const DAY = 86400_000;
const today = () => new Date(new Date().toDateString()).getTime();

/** その PC の時刻での日付(2026-12-24)。 */
export function day(value) {
  const at = new Date(value);
  return Number.isNaN(+at) ? '' : `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}-${String(at.getDate()).padStart(2, '0')}`;
}

/** 「今日」「3 日前」「2 か月前」。 */
export function ago(value) {
  const at = new Date(value);
  if (Number.isNaN(+at)) return '';
  const days = Math.round((today() - new Date(at.toDateString()).getTime()) / DAY);
  if (days < 0) return `${-days} 日後`;
  if (days === 0) return '今日';
  if (days === 1) return '昨日';
  if (days < 31) return `${days} 日前`;
  return days < 365 ? `${Math.floor(days / 30.4)} か月前` : `${Math.floor(days / 365)} 年前`;
}

export const when = value => value ? h('time', { datetime: value, title: day(value) }, ago(value)) : null;
export const number = value => value.toLocaleString('ja-JP');

// ---------------------------------------------------------------------------
// そのほか
// ---------------------------------------------------------------------------

/** 続けて呼ばれたら、最後の 1 回だけを動かす。signal が切れた後(画面が替わった後)は、動かさない。 */
export function later(act, wait = 160, signal) {
  let timer = 0;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => signal?.aborted || act(...args), wait);
  };
}

/** 題名と説明に書いてある `…` を、本文と同じコードの形にする。show は、文字の見せ方(当たった語に印を付けるときなど)。 */
export const titled = (text, show = t => [t]) => text.split(/`([^`]+)`/).flatMap((part, i) => i % 2 ? [h('code', null, show(part))] : part ? show(part) : []);
/** 飾りを付けられない所(ブラウザのタブ、図、選ぶ欄)では、印だけを外す。 */
export const bare = text => text.replace(/`([^`]+)`/g, '$1');

/** 日本語の変換を決めるための Enter や矢印を、操作と取り違えない。 */
export const typing = event => event.isComposing || event.keyCode === 229;

/** 文字を打つ所にいるか。1 文字の近道は、ここでは働かせない。 */
export const editing = target => target instanceof Element && Boolean(target.closest('input:not([type=checkbox], [type=radio], [type=range]), textarea, select, [contenteditable]'));

/** 日本語の題名も含めた、見比べる形(全角と半角、大文字と小文字を区別しない)。サーバーの query.fold と同じ。 */
export const fold = text => text.normalize('NFKC').toLowerCase();

let count = 0;
/** 画面の中で 1 つだけの id。 */
export const fresh = name => `${name}-${count += 1}`;

const KEEP = 'llm-wiki:';
const unsaved = new Map();  // 保存できない設定のブラウザでは、開いている間だけ覚える
const shape = value => Array.isArray(value) ? 'array' : typeof value;
/** この画面だけの覚え(しおり、開いた順、明るさ)。wiki には書かない。形の違うものが入っていたら、無いのと同じ。 */
export const keep = {
  get(name, other) {
    let found = unsaved.get(name);
    try {
      found ??= JSON.parse(localStorage.getItem(KEEP + name));
    } catch { /* 読めないものは、無いのと同じ */ }
    return found == null || other != null && shape(found) !== shape(other) ? other : found;
  },
  set(name, value) {
    try {
      localStorage.setItem(KEEP + name, JSON.stringify(value));
      unsaved.delete(name);
    } catch {
      unsaved.set(name, value);
    }
  },
};

/** 画面の隅に短く出す知らせ。枠は最初から置いてある(後から足した枠の中身は、読み上げられないことがある)。 */
export function say(text, undo = null) {
  const box = document.querySelector('dialog[open] .said') ?? document.getElementById('say');
  fill(box, text, undo ? h('button', { type: 'button', on: { click: () => (box.replaceChildren(), undo()) } }, '元に戻す') : null);
  clearTimeout(say.timer);
  const close = () => box.matches(':hover, :focus-within') ? say.timer = setTimeout(close, 1000) : box.replaceChildren();
  say.timer = setTimeout(close, Math.max(undo ? 8000 : 4000, text.length * 120));  // 長い知らせは、読み終わるまで
}

export async function copy(text, done = 'コピーしました') {
  try {
    await navigator.clipboard.writeText(text);
    say(done);
  } catch {
    say('コピーできませんでした。ブラウザの設定で、この画面にコピーを許可してください');
  }
}

// この端末だけの、この wiki についての覚え: しおり、最近見たページ、まだ見ていない変更。wiki には何も書かない。

import { keep, say } from './dom.js';
import { wiki } from './store.js';

export const mine = {
  get: (name, other) => keep.get(`${name}:${wiki.key}`, other),
  set: (name, value) => keep.set(`${name}:${wiki.key}`, value),
};

// ---------------------------------------------------------------------------
// 最近見たページ
// ---------------------------------------------------------------------------

export function visited(path) {
  mine.set('recent', [path, ...mine.get('recent', []).filter(p => p !== path)].slice(0, 30));
}

/** 新しい順。except は、いま開いているページ。 */
export const recent = (most, except = '') => mine.get('recent', []).filter(p => p !== except).map(path => wiki.by.get(path)).filter(Boolean).slice(0, most);

// ---------------------------------------------------------------------------
// しおり。ページだけでなく、検索・一覧・グラフの、いまの見方もはさめる
// ---------------------------------------------------------------------------

export const marks = () => mine.get('marks', []);
export const marked = url => marks().some(m => m.url === url);

/** しおりが変わるたびに draw を呼ぶ。el が画面から外れていたら、呼ぶのをやめる。 */
export function onMarks(el, draw) {
  const run = () => el.isConnected ? draw() : removeEventListener('marks', run);
  addEventListener('marks', run);
}

export function toggleMark(url, title) {
  const before = marks();
  const rest = before.filter(m => m.url !== url);
  const added = rest.length === before.length;
  const keep = list => (mine.set('marks', list), dispatchEvent(new CustomEvent('marks')));
  keep(added ? [{ url, title }, ...rest] : rest);
  if (added) say('しおりをはさみました');
  else say('しおりを外しました', () => keep(before));
  return added;
}

// ---------------------------------------------------------------------------
// まだ見ていない変更
// ---------------------------------------------------------------------------

/** 前に「全部見た」時より後に変わって、まだ開いていないページか。初めて開いたときは、そこから数え始める。 */
export function unseen(row) {
  const since = mine.get('since', null);
  if (!since) mine.set('since', new Date().toISOString());
  return Boolean(since) && new Date(row.updated) > new Date(since) && mine.get('read', {})[row.path] !== row.updated;
}

export function sawPage(row) {
  if (unseen(row)) mine.set('read', { ...mine.get('read', {}), [row.path]: row.updated });
}

export function sawAll() {
  mine.set('since', new Date().toISOString());
  mine.set('read', {});
}

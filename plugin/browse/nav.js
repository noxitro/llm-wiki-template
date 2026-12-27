// 行き先と履歴。URL を書き換えるのは、ここだけ。
//
// 履歴の 1 つ 1 つに、小さな覚えを付ける(出した件数、たどったリンク、探した結果の並び)。戻ったときと読み直したときに、もとの見え方に戻すために使う。

const nav = globalThis.navigation;

/** いまの履歴に付けた覚え。 */
export const kept = () => (nav ? nav.currentEntry?.getState() : history.state) ?? {};

export function remember(patch) {
  const next = { ...kept(), ...patch };
  if (nav) nav.updateCurrentEntry({ state: next });
  else history.replaceState(next, '');
}

const place = () => location.pathname + location.search;
let last = place();
/** Navigation API の無いブラウザで、戻る・進むの行き先が、いま出している所と違うか。ページの中の移動(#)だけなら、違わない。 */
export const strayed = () => !nav && place() !== last;

/** 画面の見方が変わったことを、URL に写す。push なら、戻れるように 1 つ積む。 */
export function write(url, push = false) {
  if (nav?.transition) return;  // もう別の所へ移っている途中。ここで書くと、その移動が取り消される
  if (url === location.pathname + location.search + location.hash) return;
  const y = Math.round(scrollY);
  const before = push ? { y } : kept();
  if (push) remember({ y });
  history[push ? 'pushState' : 'replaceState'](null, '', url);  // これだけだと、覚えは消える
  remember(before);
  last = place();
}

export const go = (url, start) => nav ? nav.navigate(url, { state: start }) : location.assign(url);

// 探した語に、印を付ける。一覧では mark 要素で、本文では要素を足さずに(CSS の ::highlight)。

import { fold, h } from './dom.js';

/** words(見比べる形)の出てくる所を、[始め, 終わり] で前から。全角と半角で文字の数が変わるので、1 文字ずつ対応を取る。 */
function spots(text, words) {
  let low = '';
  let i = 0;
  const at = [];
  for (const c of text) {
    const f = fold(c);
    for (let k = 0; k < f.length; k += 1) at.push(i);
    low += f;
    i += c.length;
  }
  at.push(i);
  const found = [];
  for (const word of words) if (word) for (let from = low.indexOf(word); from >= 0; from = low.indexOf(word, from + word.length)) found.push([at[from], at[from + word.length]]);
  let last = 0;
  return found.sort((a, b) => a[0] - b[0] || b[1] - a[1]).filter(([a, b]) => a >= last && (last = b));
}

/** 文字の並びにする。当たった所だけ mark になる。 */
export function lit(text, words) {
  const out = [];
  let from = 0;
  for (const [a, b] of spots(text, words)) {
    out.push(text.slice(from, a), h('mark', null, text.slice(a, b)));
    from = b;
  }
  return [...out, text.slice(from)].filter(Boolean);
}

/** 組み立てた行内の並びに。コードやリンクの中の文字にも、印を付ける。 */
export function litInside(nodes, words) {
  return nodes.flatMap(node => {
    if (typeof node === 'string') return lit(node, words);
    const walk = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    const texts = [];
    while (walk.nextNode()) if (!walk.currentNode.parentElement.closest('.cited, .unseen')) texts.push(walk.currentNode);
    for (const text of texts) text.replaceWith(...lit(text.data, words));
    return [node];
  });
}

/** root の中の文字のノードを、続けて読む分ごとに。コードは、色分けで語の途中でも分かれているので、囲み 1 つを 1 続きとする。 */
function* strings(root) {
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let [code, texts] = [null, []];
  while (walk.nextNode()) {
    const inside = walk.currentNode.parentElement.closest('pre');
    if (texts.length && !(inside && inside === code)) {
      yield texts;
      texts = [];
    }
    code = inside;
    texts.push(walk.currentNode);
  }
  if (texts.length) yield texts;
}

/** root の中の、出てくる所の全部を光らせ、その範囲を前から返す。name は、本文(hit)と小窓(peek)で別。 */
export function light(root, words, name = 'hit') {
  CSS.highlights?.delete(name);
  if (!root || !words.length || !CSS.highlights) return [];
  const ranges = [];
  for (const texts of strings(root)) {
    if (ranges.length >= 2000) break;
    let [i, from] = [0, 0];
    const at = (n, end) => {  // つないだ文字の n 番目が、どの文字のノードの何番目か。前から順に聞く
      while (n > from + texts[i].length || n === from + texts[i].length && !end) from += texts[i++].length;
      return [texts[i], n - from];
    };
    for (const [a, b] of spots(texts.map(t => t.data).join(''), words)) {
      const range = new Range();
      range.setStart(...at(a, false));
      range.setEnd(...at(b, true));
      ranges.push(range);
    }
  }
  CSS.highlights.set(name, new Highlight(...ranges));
  return ranges;
}

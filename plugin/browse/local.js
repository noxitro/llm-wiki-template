// まわりのグラフ: 1 つのページを真ん中にした、つながりの近い順の小さいグラフ。つながる理由は、下の一覧に出る。

import { fill, h, number } from './dom.js';
import { graph } from './graph.js';
import { go } from './nav.js';
import { around } from './net.js';
import { failed, waiting } from './parts.js';
import { pageUrl, to } from './store.js';

export function neighbours(path, signal) {
  const box = h('figure', { class: 'near' }, h('div', { class: 'near-map' }, waiting(5)));
  const show = async () => {
    try {
      const found = await around(path);
      if (signal.aborted) return;
      if (!found) return void fill(box, h('p', { class: 'soft' }, '廃止や「使わない」のページは、グラフには出しません。'));
      const [row] = found.rows;
      if (found.rows.length < 2) return void fill(box, h('p', { class: 'soft' }, [...row.in, ...row.out].some(r => r !== row) ? 'つながるのは、廃止や「使わない」のページだけなので、グラフには出しません。' : 'リンクも、似た話題のページも、まだありません。'));
      const board = graph({
        press: (i, event) => {
          if (i < 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;  // 点の上のリンクが、別のタブで開く
          event.preventDefault();
          if (i !== found.me) go(pageUrl(found.rows[i].path));
        },
        moved() {},
      }, signal, { label: `このページのまわりのグラフ。つながるページは ${number(found.rows.length - 1)}`, short: 11 });
      fill(box, h('div', { class: 'near-map' }, board.el), h('figcaption', null, found.left > 0 ? h('span', null, `ほかに ${number(found.left)} ページ`) : null, h('a', { href: to('map', { at: path }) }, 'グラフで開く')));
      board.show(found, () => board.fit());
    } catch (error) {
      if (!signal.aborted) fill(box, failed(error, show));
    }
  };
  show();
  return box;
}

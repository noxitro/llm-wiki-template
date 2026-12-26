// 近所の図: 案内図を、1 つのページを真ん中にして切り取ったもの。
// 案内図と同じ絵なので、ページを移っても、町のどこにいるかが分かる。つながるページの名前と理由は、下の一覧に出る。

import { chart } from './chart.js';
import { fill, h, number } from './dom.js';
import { go } from './nav.js';
import { failed, waiting } from './parts.js';
import { pageUrl, to, wiki } from './store.js';
import { town } from './town.js';

export function neighbours(path, signal) {
  const box = h('figure', { class: 'near' }, h('div', { class: 'near-map' }, waiting(5)));
  const show = async () => {
    try {
      const found = await town();
      if (signal.aborted) return;
      const me = found.number.get(path);
      if (me === undefined) return void fill(box, h('p', { class: 'soft' }, '廃止したページは、案内図には出しません。'));
      const row = wiki.by.get(path);
      const board = chart({
        press: (i, event) => {
          if (i < 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;  // 点の上のリンクが、別のタブで開く
          event.preventDefault();
          if (i !== me) go(pageUrl(board.town.rows[i].path));
        },
        moved() {},
      }, signal, { still: `案内図の、このページの近所。つながるページは ${number(new Set([...row.out, ...row.in]).size)}` });
      fill(box, h('div', { class: 'near-map' }, board.el), h('figcaption', { class: 'ties-key' },
        row.out.length ? h('span', { class: 'out' }, `ここから ${number(row.out.length)}`) : null, row.in.length ? h('span', { class: 'in' }, `ここへ ${number(row.in.length)}`) : null,
        h('a', { href: to('map', { at: path }) }, '案内図で見る')));
      board.show(found, () => board.centre(me));
      board.pick(me, 1);
    } catch (error) {
      if (!signal.aborted) fill(box, failed(error, show));
    }
  };
  show();
  return box;
}

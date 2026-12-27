// 入口に置く、案内図の縮小。押すと、案内図を開く。

import { chart } from './chart.js';
import { fill, h, icon } from './dom.js';
import { failed, waiting } from './parts.js';
import { to } from './store.js';
import { town } from './town.js';

export function overview(signal) {
  const box = h('div', { class: 'town' }, waiting(5));
  const show = async () => {
    try {
      const found = await town();
      if (signal.aborted) return;
      const board = chart({ press() {}, moved() {} }, signal, { still: '案内図の縮小' });
      fill(box, h('a', { href: to('map') }, board.el, h('span', { class: 'town-go' }, '案内図を開く', icon('right'))));
      board.show(found, () => board.fit());
    } catch (error) {
      if (!signal.aborted) fill(box, failed(error, show));
    }
  };
  show();
  return box;
}

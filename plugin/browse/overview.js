// 入口に置く、グラフの縮小。押すと、グラフの画面を開く。

import { fill, h, icon } from './dom.js';
import { graph } from './graph.js';
import { net } from './net.js';
import { failed, waiting } from './parts.js';
import { to } from './store.js';

export function overview(signal) {
  const box = h('div', { class: 'town' }, waiting(5));
  const show = async () => {
    try {
      const found = await net();
      if (signal.aborted) return;
      const board = graph({ press() {}, moved() {} }, signal, { still: 'グラフの縮小' });
      fill(box, h('a', { href: to('map') }, board.el, h('span', { class: 'town-go' }, 'グラフを開く', icon('right'))));
      board.show(found, () => board.fit());
    } catch (error) {
      if (!signal.aborted) fill(box, failed(error, show));
    }
  };
  show();
  return box;
}

// layout.js を、画面と別のスレッドで動かす。1 万ページでも、画面が止まらない。

import { createLayout } from './layout.js';

onmessage = ({ data: { paths, links } }) => {
  const layout = createLayout(paths, links);
  while (layout.step());
  const at = layout.write();
  postMessage({ folders: layout.folders.map(({ path, name, depth, x, y, r }) => ({ path, name, depth, x, y, r })), half: layout.half, at }, [at.buffer]);
};

// 町の形: 案内図の中での、ページの場所。名前とリンクだけから決まるので、いつ・どの PC で開いても、同じ所にある。

import { alive, site, wiki } from './store.js';

// CSP で、スクリプトの URL は決まった作り方のものしか使えない。ここでは、この 1 つだけを通す
const policy = globalThis.trustedTypes?.createPolicy('llm-wiki', { createScriptURL: () => '/app/layout-worker.js' });

/** 並べ方と、いちばん外のまとまりの決め方。場所のほかは、まとまりの中を scope で分ける。 */
export const WAYS = {
  '': ['場所'],
  link: ['つながり', () => ''],
  type: ['種類', r => site.kinds[r.type] ?? r.type],
  state: ['状態', r => site.states[r.state]],
  tag: ['タグ', (r, rank) => r.tag.toSorted((a, b) => rank.get(b) - rank.get(a))[0]],
  user: ['書いた人', r => r.user],
};

let made = new Map();  // 並べ方 → 計算。wiki が変わったら、全部捨てる
let mark = '';

/**
 * { rows, number, links, folders, home, half, at }。at は [x0, y0, x1, y1, …] で、rows と同じ順。
 * 廃止のページは入れず、そこへのリンクは、まとめた先へつなぐ。wiki が変わるまで、並べ方ごとに 1 回だけ計算する。
 */
export function town(way = '') {
  if (mark !== `${wiki.key} ${wiki.version}`) {
    mark = `${wiki.key} ${wiki.version}`;
    made = new Map();
  }
  if (!made.has(way)) {
    const run = build(way);
    made.set(way, run);
    run.catch(() => made.delete(way));
  }
  return made.get(way);
}

async function build(way) {
  const rows = alive(wiki.rows);
  const number = new Map(rows.map((r, i) => [r.path, i]));
  const now = row => {
    for (let n = 0; row?.state === 'deprecated' && n < 9; n += 1) row = wiki.by.get(row.next);
    return number.get(row?.path);
  };
  const seen = new Set();
  const links = [];
  for (const [from, to] of wiki.edges) {
    const [a, b] = [now(wiki.rows[from]), now(wiki.rows[to])];
    if (a === undefined || b === undefined || a === b || seen.has(a * rows.length + b)) continue;
    seen.add(a * rows.length + b);
    links.push(a, b);
  }
  const rank = new Map();
  for (const tag of rows.flatMap(r => r.tag)) rank.set(tag, (rank.get(tag) ?? 0) + 1);
  const of = WAYS[way][1];
  const flat = text => text.replaceAll('/', '\u2215');
  const paths = rows.map(r => of ? `${flat(of(r, rank) || (way === 'link' ? ' ' : 'なし'))}/${way === 'link' ? ' ' : r.scope}/${flat(r.path)}` : r.path);
  const found = await arrange(paths, links);
  const there = new Set(found.folders.map(f => f.path));
  const home = paths.map(p => {
    let folder = p.slice(0, p.lastIndexOf('/'));
    while (folder && !there.has(folder)) folder = folder.slice(0, folder.lastIndexOf('/'));  // 深いフォルダは、layout.js が 1 つにまとめる
    return folder;
  });
  return { ...found, way, rows, number, now, links, home };
}

/** Worker に頼む。使えなければ、画面が止まらないように、ここで少しずつ進める(結果は同じ)。 */
function arrange(paths, links) {
  return new Promise((done, fail) => {
    const here = async () => {
      const layout = (await import('./layout.js')).createLayout(paths, links);
      (function some() {
        for (const end = performance.now() + 8; performance.now() < end;) if (!layout.step()) return done({ folders: layout.folders, half: layout.half, at: layout.write() });
        setTimeout(some);
      })();
    };
    try {
      const run = new Worker(policy?.createScriptURL('') ?? '/app/layout-worker.js', { type: 'module' });
      run.onmessage = ({ data }) => {
        run.terminate();
        done(data);
      };
      run.onerror = () => {
        run.terminate();
        here().catch(fail);
      };
      run.postMessage({ paths, links });
    } catch {
      here().catch(fail);
    }
  });
}

const COLUMNS = 'ABCDEFGH';
const LINES = 6;
export const GRID = [COLUMNS, LINES];

/** ページの番号 → 升目の番地(C-4)。紙の地図の索引と同じに、名前から場所を見つけるために使う。 */
export function square({ half: [hx, hy], at }, i) {
  const [x, y] = [at[2 * i], at[2 * i + 1]];
  const c = Math.max(0, Math.min(COLUMNS.length - 1, Math.floor((x + hx) / (2 * hx) * COLUMNS.length)));
  const l = Math.max(0, Math.min(LINES - 1, Math.floor((y + hy) / (2 * hy) * LINES)));
  return `${COLUMNS[c]}-${l + 1}`;
}

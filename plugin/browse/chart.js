// 案内図の絵と操作。town.js の決めた場所に描き、動かし、どのページを指しているかを答える。
//
// 絵は 3 枚。土台(升目・地区・道・点)と、ページと話題の名前は、裏で描いておき、動かしている間はそれをずらすだけにする(1 万ページでも、引っかからない)。
// 上の絵(選んだページとそのつながり、地区の札、縁の文字)は、いつも描き直す。点の上には本物のリンクを 1 つ重ねるので、Ctrl を押しながら開くことも、右クリックもできる。
//
// 入口の縮小図と、ページの横の近所の図も、これで描く(still)。どこで見ても、同じ町の、同じ絵になる。

import { bare, h } from './dom.js';
import { pageUrl, wiki } from './store.js';
import { GRID } from './town.js';

const INKS = ['ink', 'face', 'here', 'link', 'soft', 'sunk', 'line', 'road', 'curb', 'paper'];
const FAT = 18;        // 地区は、話題の円より、これだけ外まで塗る
const FEW = 1500;      // これより少なければ、動かしている間も、毎回描き直す
const PLAIN = 900;     // リンクがこれより少なければ、引いて見ているときも、全部の線を引く
const NAMES = 150;     // 一度に出す、ページの名前の数
const HEM = 22;        // 縁の文字(A〜H と 1〜6)を置く幅
const KEYS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', '+': 'in', ';': 'in', '=': 'in', '-': 'out', 0: 'fit' };
const brief = name => name.length > 28 ? `${name.slice(0, 27)}…` : name;  // 図の上の名前。全部は、押したときと一覧に出る
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const shapes = new WeakMap();  // 町 → 描く前に 1 回だけ計算したもの

/** 文字を置く場所取り。先に置いた四角と重ならない所だけを使う。 */
function room() {
  const CELL = 48;
  const cells = new Map();
  const over = ([l, t, r, b]) => {
    const keys = [];
    for (let x = Math.floor(l / CELL); x <= r / CELL; x += 1) for (let y = Math.floor(t / CELL); y <= b / CELL; y += 1) keys.push(x * 4096 + y);
    return keys;
  };
  return {
    take(box) {
      for (const key of over(box)) {
        if (!cells.has(key)) cells.set(key, []);
        cells.get(key).push(box);
      }
    },
    free: box => !over(box).some(key => cells.get(key)?.some(o => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1])),
  };
}

/**
 * say は、図の上で起きたことの知らせ先: press(番号、無ければ -1、出来事)、moved()(見える範囲が変わった)。
 * covers は、図に重ねて置いた部品。still は、動かさない図(切り抜きと縮小)のときの、図の説明。
 */
export function chart(say, signal, { covers = [], still = '' } = {}) {
  const canvas = h('canvas', { 'aria-hidden': 'true' });
  const spot = h('a', { class: 'spot', href: '#', hidden: true, tabindex: still ? -1 : null }, h('span'));
  const probes = h('div', { class: 'inks', 'aria-hidden': 'true' }, Array.from({ length: 9 }, (_, i) => h('i', { class: `z${i}` })), INKS.map(name => h('i', { class: `ink-${name}` })));
  const el = h('div', still ? { class: 'board still', role: 'img', 'aria-label': still } : { class: 'board', role: 'group', tabindex: 0, 'aria-label': '案内図。矢印キーで動かし、+ と - で拡大と縮小、0 で全体' }, canvas, probes, spot);
  const ctx = canvas.getContext('2d');
  const base = document.createElement('canvas');
  const under = base.getContext('2d');
  const words = document.createElement('canvas');
  const over = words.getContext('2d');
  const view = { k: 1, x: 0, y: 0 };  // 画面 = 図 × k + (x, y)
  const wide = new Map();             // 書体と文字 → 幅
  let t = null;        // 町と、描く前に 1 回だけ計算したもの
  let look = { tint: null, on: null, gone: null, ties: [], grounds: false };
  let color = null;
  let face = 'sans-serif';
  let [W, H, D] = [0, 0, 1];
  let whole = 1;       // 全体が入る拡大率
  let picked = -1;
  let depth = 1;
  let hover = -1;
  let drawn = null;    // 下の絵を描いたときの view
  let queued = 0;
  let calmed = 0;
  let start = null;    // 大きさが決まったら、最初にすること
  let flag = null;     // 札の四角
  let roof = 0;        // 図の上の端に重ねた札の高さ。縁の文字と地区の札は、その下に出す

  // -------------------------------------------------------------- 用意

  function inks() {
    const of = i => getComputedStyle(probes.children[i]);
    color = { dot: Array.from({ length: 9 }, (_, i) => of(i).color), ground: Array.from({ length: 9 }, (_, i) => of(i).backgroundColor), sign: Array.from({ length: 9 }, (_, i) => of(i).borderTopColor), ...Object.fromEntries(INKS.map((name, i) => [name, of(9 + i).color])) };
    face = getComputedStyle(el).fontFamily;
    wide.clear();
  }

  function prepare(found) {
    if (!shapes.has(found)) shapes.set(found, shape(found));
    return shapes.get(found);
  }

  function shape(found) {
    const { rows, links, folders, home, half: [hx, hy] } = found;
    const out = rows.map(() => []);
    const into = rows.map(() => []);
    for (let e = 0; e < links.length; e += 2) {
      out[links[e]].push(links[e + 1]);
      into[links[e + 1]].push(links[e]);
    }
    const near = out.map((o, i) => [...new Set([...o, ...into[i]])]);
    const wards = folders.filter(f => f.depth === 1).map(f => ({ ...f, blocks: folders.filter(b => b.depth === 2 && b.path.startsWith(`${f.path}/`)) }));
    for (const w of wards) if (!w.blocks.length) w.blocks = [w];
    const leaf = new Map(folders.map((f, i) => [f.path, i]));
    const at = home.map(p => leaf.get(p.split('/', 2).join('/')) ?? leaf.get(p));  // 道は、話題どうしにだけ引く。その下のフォルダは、同じ円の中にある
    const inner = [];
    const outer = [];
    const count = new Map();  // まとまりから、まとまりへの、リンクの数
    for (let e = 0; e < links.length; e += 2) {
      const [a, b] = [at[links[e]], at[links[e + 1]]].sort((p, q) => p - q);
      (a === b ? inner : outer).push(links[e], links[e + 1]);
      if (a !== b) count.set(a * folders.length + b, (count.get(a * folders.length + b) ?? 0) + 1);
    }
    const strong = folders.map(() => []);
    for (const [key, n] of count) for (const f of [Math.floor(key / folders.length), key % folders.length]) strong[f].push([n, key]);
    const main = new Set(strong.flatMap(list => list.sort((p, q) => q[0] - p[0] || p[1] - q[1]).slice(0, 3).map(([, key]) => key)));  // 道は、話題ごとに強い 3 本だけ
    const most = Math.max(1, ...[...main].map(key => count.get(key)));
    const roads = [...main].map(key => [folders[Math.floor(key / folders.length)], folders[key % folders.length], [2, 4, 6, 9][Math.min(3, Math.floor(4 * Math.sqrt(count.get(key) / most)))]]);
    return { ...found, out, into, near, wards, blocks: wards.flatMap(w => w.blocks), inner, outer, roads, box: [-hx, -hy, hx, hy], size: Float32Array.from(near, n => 2.6 * Math.min(1 + 0.15 * Math.sqrt(n.length), 3)),  // layout.js が空けた広さと同じ比
      order: [...rows.keys()].sort((a, b) => near[b].length - near[a].length || a - b), names: rows.map(r => brief(r.path.slice(r.path.lastIndexOf('/') + 1))) };
  }

  // -------------------------------------------------------------- 見える範囲

  const X = i => t.at[2 * i] * view.k + view.x;
  const Y = i => t.at[2 * i + 1] * view.k + view.y;
  const inside = (i, edge = 0) => X(i) > edge && X(i) < W - edge && Y(i) > roof + edge && Y(i) < H - edge;

  function zoom(f, x = W / 2, y = H / 2) {
    const k = Math.min(Math.max(view.k * f, 0.7 * whole), 10);
    view.x = x - (x - view.x) * k / view.k;
    view.y = y - (y - view.y) * k / view.k;
    view.k = k;
  }

  /** 図が、画面の外へ行ってしまわないように。 */
  function hold() {
    const [x0, y0, x1, y1] = t.box;
    view.x = Math.min(W - 80 - x0 * view.k, Math.max(80 - x1 * view.k, view.x));
    view.y = Math.min(H - 80 - y0 * view.k, Math.max(80 - y1 * view.k, view.y));
  }

  /** その四角が、縁の文字の内側に、全部入るように。 */
  function aim([x0, y0, x1, y1], most = 10) {
    const [left, top] = [HEM, roof + HEM];
    const k = Math.min(most, (W - left - 8) / Math.max(1, x1 - x0), (H - top - 8) / Math.max(1, y1 - y0));
    return { k, x: (left + W - 8) / 2 - k * (x0 + x1) / 2, y: (top + H - 8) / 2 - k * (y0 + y1) / 2 };
  }
  /** 近くへ寄っても、あまり大きくならないなら、全体を出す(町のどこなのかが、縁の文字で分かる)。 */
  function frame(box, most) {
    const near = aim(box, most);
    Object.assign(view, near.k < 2 * whole ? aim(t.box) : near);
  }
  const full = () => Object.entries(aim(t.box)).every(([key, value]) => Math.abs(view[key] - value) < 0.01);
  const fitted = () => Math.min((W - HEM - 8) / (t.box[2] - t.box[0]), (H - HEM - 8) / (t.box[3] - t.box[1]));
  const around = list => list.reduce((q, i) => [Math.min(q[0], t.at[2 * i] - 20), Math.min(q[1], t.at[2 * i + 1] - 20), Math.max(q[2], t.at[2 * i] + 20), Math.max(q[3], t.at[2 * i + 1] + 20)], [Infinity, Infinity, -Infinity, -Infinity]);

  /** 見える範囲を変える。動きを減らす設定では、1 回で移る。 */
  let gliding = 0;
  function glide(change) {
    const from = { ...view };
    change();
    hold();
    const to = { ...view };
    cancelAnimationFrame(gliding);
    if (calm.matches) return ask();
    const since = performance.now();
    Object.assign(view, from);
    (function go() {
      const p = Math.min((performance.now() - since) / 200, 1);
      const q = 1 - (1 - p) ** 3;
      for (const key of ['k', 'x', 'y']) view[key] = from[key] + (to[key] - from[key]) * q;
      ask();
      if (p < 1) gliding = requestAnimationFrame(go);
    })();
  }
  const moves = {
    in: () => zoom(1.5), out: () => zoom(1 / 1.5), fit: () => frame(t.box),
    left: () => { view.x += W / 5; }, right: () => { view.x -= W / 5; }, up: () => { view.y += H / 5; }, down: () => { view.y -= H / 5; },
  };

  // -------------------------------------------------------------- 下の絵

  const there = i => !look.gone?.[i];
  const plain = i => !look.on || Boolean(look.on[i]);  // 条件に当たっているか(条件が無ければ、全部)

  function paint() {
    const c = under;
    const { k, x, y } = view;
    const [X0, Y0, X1, Y1] = [-x / k, -y / k, (W - x) / k, (H - y) / k];
    const { at, size, rows } = t;
    c.setTransform(D, 0, 0, D, 0, 0);
    c.fillStyle = color.sunk;
    c.fillRect(0, 0, W, H);
    c.setTransform(D * k, 0, 0, D * k, D * x, D * y);
    c.lineCap = c.lineJoin = 'round';
    sheet(c);
    c.globalAlpha = 0.86;  // 升目の線が、地区の下に、かすかに見えるように
    for (const w of t.wards) {  // 地区は、話題の円を太らせて、合わせた形
      c.fillStyle = look.grounds ? color.ground[look.grounds(w.name)] : color.sunk;
      c.beginPath();
      for (const b of w.blocks) {
        c.moveTo(b.x + b.r + FAT, b.y);
        c.arc(b.x, b.y, b.r + FAT, 0, 7);
      }
      c.fill();
    }
    c.globalAlpha = look.on ? 0.5 : 1;
    for (const [ink, more] of [[color.curb, 2], [color.road, 0]]) {  // 道は、縁を全部引いてから、白を重ねる(交わる所で、縁が切れない)
      c.strokeStyle = ink;
      for (const [a, b, w] of t.roads) {
        c.lineWidth = Math.max(w, 1.2 / k) + more / k;
        c.beginPath();
        c.moveTo(a.x, a.y);
        c.lineTo(b.x, b.y);
        c.stroke();
      }
    }
    // 100 本ごとに区切ると、重なった所の濃さが残り、長すぎる 1 本の path にもならない
    const lines = (list, alpha, wanted) => {
      c.globalAlpha = alpha;
      c.lineWidth = 1 / D / k;  // 実際の 1 画素。GPU の無い PC では、2 画素の線は何倍も重い
      c.beginPath();
      let n = 0;
      for (let e = 0; e < list.length; e += 2) {
        const [i, j] = [list[e], list[e + 1]];
        if (!there(i) || !there(j) || (plain(i) && plain(j)) !== wanted) continue;
        const [a, b] = [2 * i, 2 * j];
        if ((at[a] < X0 && at[b] < X0) || (at[a] > X1 && at[b] > X1) || (at[a + 1] < Y0 && at[b + 1] < Y0) || (at[a + 1] > Y1 && at[b + 1] > Y1)) continue;
        c.moveTo(at[a], at[a + 1]);
        c.lineTo(at[b], at[b + 1]);
        if ((n += 1) % 100 === 0) {
          c.stroke();
          c.beginPath();
        }
      }
      c.stroke();
      c.globalAlpha = 1;
    };
    const few = t.links.length / 2 <= PLAIN;
    const small = least();
    c.strokeStyle = color.ink;
    for (const wanted of look.on ? [false, true] : [true]) {
      const weak = wanted ? 1 : 0.25;
      if (still ? k > 0.6 : few || k > 0.45) lines(t.inner, 0.42 * weak, wanted);
      if (still ? few && k > 0.6 : few || k > 1.6) lines(t.outer, (few ? 0.3 : 0.14) * weak, wanted);
      if (look.ties.length) {
        c.setLineDash([3 / k, 3 / k]);
        lines(look.ties, 0.55 * weak, wanted);
        c.setLineDash([]);
      }
    }
    dots(c, i => !plain(i), 0.22, [X0, Y0, X1, Y1]);
    dots(c, plain, 1, [X0, Y0, X1, Y1]);
    names(over);
    drawn = { ...view };

    function dots(c, which, alpha, [l, u, r, d]) {
      const groups = Array.from({ length: 18 }, () => []);  // 色 × 中が塗ってあるか
      for (let i = 0; i < rows.length; i += 1) {
        const [px, py] = [at[2 * i], at[2 * i + 1]];
        if (px < l - 9 || px > r + 9 || py < u - 9 || py > d + 9 || !there(i) || !which(i)) continue;
        groups[look.tint[i] + (rows[i].state !== 'stable' && Math.max(size[i] * k, small) > (still ? 2.3 : 3) ? 9 : 0)].push(i);
      }
      c.globalAlpha = alpha;
      groups.forEach((list, g) => {
        if (!list.length) return;
        const hollow = g >= 9;
        c.beginPath();
        for (const i of list) {
          const s = Math.max(size[i], small / k) - (hollow ? 0.8 / k : 0);
          c.moveTo(at[2 * i] + s, at[2 * i + 1]);
          c.arc(at[2 * i], at[2 * i + 1], s, 0, 7);
        }
        c.fillStyle = hollow ? color.face : color.dot[g];
        c.fill();
        if (!hollow) return;
        c.strokeStyle = color.dot[g - 9];
        c.lineWidth = 1.8 / k;
        c.stroke();
      });
      c.globalAlpha = 1;
    }
  }

  /** 紙。升目は、町の大きさから決まるので、拡大しても動かしても、ページの番地は変わらない。 */
  function sheet(c) {
    const [x0, y0, x1, y1] = t.box;
    c.fillStyle = color.paper;
    c.fillRect(x0, y0, x1 - x0, y1 - y0);
    c.strokeStyle = color.line;
    c.lineWidth = 1 / view.k;
    c.beginPath();
    if (t.way === '') {
      const [columns, rows] = GRID;
      for (let j = 1; j < columns.length; j += 1) {
        c.moveTo(x0 + (x1 - x0) * j / columns.length, y0);
        c.lineTo(x0 + (x1 - x0) * j / columns.length, y1);
      }
      for (let j = 1; j < rows; j += 1) {
        c.moveTo(x0, y0 + (y1 - y0) * j / rows);
        c.lineTo(x1, y0 + (y1 - y0) * j / rows);
      }
    }
    c.stroke();
    c.strokeStyle = color.curb;
    c.lineWidth = 1.5 / view.k;
    c.strokeRect(x0, y0, x1 - x0, y1 - y0);
  }

  const least = () => t.rows.length <= 400 ? (still ? 2.4 : 3.4) : still ? 0.5 : 0.8;  // 点の、いちばん小さい大きさ
  const reachOf = i => Math.max(t.size[i] * view.k, least());

  /** 話題の名前と、つながりの多いページの名前。札・点・ほかの名前と重ならない所にだけ置く。 */
  function names(c) {
    const { k, x, y } = view;
    c.setTransform(D, 0, 0, D, 0, 0);
    c.clearRect(0, 0, W, H);
    const taken = room();
    const { left, top } = canvas.getBoundingClientRect();
    for (const cover of covers) taken.take((r => [r.left - left, r.top - top, r.right - left, r.bottom - top])(cover.getBoundingClientRect()));
    for (const { box } of signs()) taken.take(box);
    for (let i = 0; i < t.rows.length; i += 1) if (there(i) && plain(i) && inside(i)) taken.take(dotBox(i));
    pen(c);
    if (t.way !== 'link') {
      c.font = `700 12.5px ${face}`;
      for (const b of t.blocks) if (b.depth === 2 && b.r * k > (still ? 60 : 22)) write(c, taken, brief(b.name), [[b.x * k + x, (b.y - b.r) * k + y - 3], [b.x * k + x, (b.y - b.r) * k + y - 12], [b.x * k + x, (b.y + b.r) * k + y + 5]]);
    }
    if (still || (k <= 0.8 && !look.on)) return;
    c.font = `12px ${face}`;
    let n = 0;
    for (const i of t.order) if (there(i) && plain(i) && inside(i) && write(c, taken, t.names[i], sides(i, measure(c, t.names[i]))) && (n += 1) >= NAMES) break;
  }

  const dotBox = (i, more = 1) => [X(i) - reachOf(i) - more, Y(i) - reachOf(i) - more, X(i) + reachOf(i) + more, Y(i) + reachOf(i) + more];
  /** 点の名前を置く所の候補: 下・上・右・左。 */
  function sides(i, w) {
    const r = reachOf(i);
    return [[X(i), Y(i) + r + 10], [X(i), Y(i) - r - 10], [X(i) + r + 6 + w / 2, Y(i)], [X(i) - r - 6 - w / 2, Y(i)]];
  }

  /** 候補の中の、初めの空いている所に書き、その四角を返す。どこも空いていなければ、書かない。lead は、文字の前に空けておく幅。 */
  function write(c, taken, text, places, lead = 0) {
    if (!text.trim()) return null;
    const half = (measure(c, text) + lead) / 2 + 2;
    for (const [px, py] of places) {
      if (px + half < 0 || px - half > W || py < roof || py > H) continue;
      const at = Math.max(half + 4, Math.min(W - half - 4, px));  // 端で切れないように
      const box = [at - half, py - 7, at + half, py + 7];
      if (!taken.free(box)) continue;
      taken.take(box);
      c.strokeText(text, at + lead / 2, py);
      c.fillText(text, at + lead / 2, py);
      return box;
    }
    return null;
  }

  function measure(c, text) {
    const key = c.font + text;
    if (!wide.has(key)) wide.set(key, c.measureText(text).width);
    return wide.get(key);
  }

  /** 縁の文字と、地区の札の場所。札は、地区の上の縁に掛け、上の縁が画面の外にある間は、画面の上に留める。 */
  function signs() {
    const { k, x, y } = view;
    const out = [];
    if (t.way === '') {
      const run = (n, from, to, size, first, add) => {
        for (let j = 0; j < n; j += 1) {
          const [a, b] = [Math.max(from + (to - from) * j / n, first), Math.min(from + (to - from) * (j + 1) / n, size)];
          if (b - a > (still ? 12 : 20)) add(j, (a + b) / 2);
        }
      };
      const [x0, y0, x1, y1] = [t.box[0] * k + x, t.box[1] * k + y, t.box[2] * k + x, t.box[3] * k + y];
      const letter = (text, px, py) => out.push({ text: String(text), px, py, box: [px - 7, py - 8, px + 7, py + 8] });
      run(GRID[0].length, x0, x1, W, 0, (j, p) => letter(GRID[0][j], p, Math.max(roof + 11, y0 - 11)));
      run(GRID[1], y0, y1, H, roof, (j, p) => letter(j + 1, Math.max(11, x0 - 11), p));
    }
    under.font = `700 ${still ? 12 : 14}px ${face}`;
    for (const ward of t.wards) {
      if (!ward.name.trim()) continue;
      const top = ward.blocks.reduce((a, b) => b.y - b.r < a.y - a.r ? b : a);
      const low = Math.max(...ward.blocks.map(b => b.y + b.r)) * k + y;
      const [left, right] = [Math.min(...ward.blocks.map(b => b.x - b.r)) * k + x, Math.max(...ward.blocks.map(b => b.x + b.r)) * k + x];
      if (low < roof + 40 || right < 20 || left > W - 20 || (top.y - top.r) * k + y > H) continue;
      const [half, tall] = [measure(under, ward.name) / 2 + (still ? 6 : 9), still ? 9 : 12];
      let py = Math.max(roof + HEM + tall, (top.y - top.r - FAT) * k + y - 2);
      const px = Math.max(half + HEM + 2, Math.min(W - half - 6, Math.max(left + half, Math.min(right - half, top.x * k + x))));
      if (picked >= 0 && Math.abs(X(picked) - px) < half + 14 && Math.abs(Y(picked) - py) < tall + 14) {  // 現在地の印には、掛けない
        const above = Y(picked) - 15 - tall;
        py = above > roof + tall ? above : Y(picked) + 15 + tall;
      }
      out.push({ text: ward.name, px, py, ward, box: [px - half, py - tall, px + half, py + tall] });
    }
    return out;
  }

  function pen(c) {
    Object.assign(c, { textAlign: 'center', textBaseline: 'middle', lineJoin: 'round', lineWidth: 3.5, strokeStyle: color.paper, fillStyle: color.ink });
  }

  // -------------------------------------------------------------- 上の絵

  function hang(c, list) {
    for (const { text, px, py, ward, box: [l, u, r, d] } of list) {
      pen(c);
      if (ward) {
        c.fillStyle = look.grounds ? color.sign[look.grounds(text)] : color.sign[0];
        c.beginPath();
        c.roundRect(l, u, r - l, d - u, 4);
        c.fill();
        c.fillStyle = '#fff';
        c.font = `700 ${still ? 12 : 14}px ${face}`;
      } else {
        c.font = `700 ${still ? 11 : 12}px ${face}`;
        c.fillStyle = color.soft;
        c.strokeText(text, px, py);
      }
      c.fillText(text, px, py + 0.5);
    }
  }

  /** 選んだページと、つながるページ。線は、元が太く、先が細い(矢じりは、重なると読めない)。つながるページの番号を返す。 */
  function reach(i, steps) {
    const c = ctx;
    const { k } = view;
    const level = new Map([[i, 0]]);
    for (const [j, n] of level) if (n < steps) for (const q of t.near[j]) if (!level.has(q) && there(q)) level.set(q, n + 1);  // Map は、足しながら順に見られる
    c.globalAlpha = still ? 0.3 : 0.66;
    c.fillStyle = color.paper;
    c.fillRect(0, 0, W, H);
    const wedge = (a, b, w) => {
      const [ax, ay, bx, by] = [X(a), Y(a), X(b), Y(b)];
      const d = Math.hypot(bx - ax, by - ay) || 1;
      const [u, v] = [(by - ay) / d, (ax - bx) / d];
      c.moveTo(ax + w * u, ay + w * v);
      c.lineTo(bx + 0.5 * u, by + 0.5 * v);
      c.lineTo(bx - 0.5 * u, by - 0.5 * v);
      c.lineTo(ax - w * u, ay - w * v);
      c.closePath();
    };
    const lines = (style, alpha, draw) => {
      c.fillStyle = style;
      c.globalAlpha = alpha;
      c.beginPath();
      draw();
      c.fill();
      c.globalAlpha = 1;
    };
    lines(color.ink, 0.3, () => { for (const [j, n] of level) if (n) for (const q of t.out[j]) if (level.get(q)) wedge(j, q, 1.4); });
    lines(color.ink, 0.85, () => { for (const j of t.into[i]) if (there(j)) wedge(j, i, 3); });
    lines(color.link, 1, () => { for (const j of t.out[i]) if (there(j)) wedge(i, j, 3); });
    for (const [j] of level) {
      const r = Math.max(t.size[j] * k, 3.5);
      const hollow = j !== i && t.rows[j].state !== 'stable';
      c.beginPath();
      c.arc(X(j), Y(j), j === i ? Math.max(r, 7) : r, 0, 7);
      c.fillStyle = j === i ? color.here : hollow ? color.face : color.dot[look.tint[j]];
      c.fill();
      c.lineWidth = j === i ? 2 : 1.8;
      c.strokeStyle = j === i ? color.face : hollow ? color.dot[look.tint[j]] : color.face;
      c.stroke();
    }
    return level;
  }

  /** つながるページの名前。選んだページの印と札・地区の札・ほかの点を隠さない。画面の外の相手は、縁に名前を出す。 */
  function near(i, level, taken) {
    const c = ctx;
    pen(c);
    c.font = `12px ${face}`;
    const [px, py] = [X(i), Y(i)];
    const EDGE = 60;
    for (const [j] of level) if (inside(j)) taken.take(dotBox(j));
    for (const [j, n] of [...level].slice(1, 60)) {
      if (inside(j)) write(c, taken, t.names[j], sides(j, measure(c, t.names[j])));
      else if (n === 1 && inside(i)) {
        const f = Math.min((X(j) < px ? px - EDGE : W - EDGE - px) / Math.abs(X(j) - px || 1), (Y(j) < py ? py - roof - HEM - 8 : H - 14 - py) / Math.abs(Y(j) - py || 1));
        const box = write(c, taken, t.names[j], [[px + (X(j) - px) * f, py + (Y(j) - py) * f]], 14);
        if (box) tip(c, box[0] + 7, box[1] + 7, Math.atan2(Y(j) - py, X(j) - px));
      }
    }
  }

  /** 画面の外の相手が、どちらにあるか。 */
  function tip(c, x, y, angle) {
    const corner = (r, a) => [x + r * Math.cos(angle + a), y + r * Math.sin(angle + a)];
    c.beginPath();
    c.moveTo(...corner(6, 0));
    c.lineTo(...corner(5, 2.4));
    c.lineTo(...corner(5, -2.4));
    c.closePath();
    c.stroke();
    c.fill();
  }

  function draw() {
    queued = 0;
    if (!t || !W || signal.aborted) return;
    const moved = () => drawn.k !== view.k || drawn.x !== view.x || drawn.y !== view.y;
    if (!drawn || (moved() && t.rows.length <= FEW)) paint();
    const f = view.k / drawn.k;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = color.sunk;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const i = picked >= 0 ? picked : hover;
    const busy = i >= 0 && there(i);
    ctx.setTransform(f, 0, 0, f, D * (view.x - drawn.x * f), D * (view.y - drawn.y * f));
    ctx.drawImage(base, 0, 0);
    if (!busy) ctx.drawImage(words, 0, 0);
    ctx.setTransform(D, 0, 0, D, 0, 0);
    const level = busy ? reach(i, picked >= 0 ? depth : 1) : null;
    const posts = signs();
    hang(ctx, posts);
    flag = label(hover >= 0 ? hover : picked, level, posts);
    if (busy) {
      const taken = room();
      for (const { box } of posts) taken.take(box);
      if (flag) taken.take(flag);
      if (inside(i)) taken.take([X(i) - 15, Y(i) - 15, X(i) + 15, Y(i) + 15]);
      near(i, level, taken);
    }
    if (moved()) {
      clearTimeout(calmed);
      calmed = setTimeout(redraw, 90);
    }
  }
  const ask = () => { queued ||= requestAnimationFrame(draw); };
  const redraw = () => {
    drawn = null;
    ask();
  };

  /** 指しているページ(無ければ、選んだページ)の上に置く、本物のリンクと札。札の四角を返す。 */
  function label(i, level, posts) {
    spot.hidden = i < 0 || !there(i) || !inside(i);
    if (spot.hidden) return null;
    const row = t.rows[i];
    const me = i === picked;
    // 選んだページの題名は、右か図の上に出ている。図では短くして、となりを隠さない
    const text = me && (still || roof) ? '現在地' : me && hover !== i ? t.names[i] : bare(row.title);
    spot.ariaLabel = text === '現在地' ? `現在地 ${bare(row.title)}` : null;
    if (spot.firstChild.textContent !== text) spot.firstChild.textContent = text;
    spot.href = pageUrl(row.path);
    spot.classList.toggle('me', me);
    spot.style.translate = `${X(i)}px ${Y(i)}px`;
    spot.firstChild.style.maxInlineSize = `${Math.min(320, W - 12)}px`;
    const [half, tall] = [spot.firstChild.offsetWidth / 2, spot.firstChild.offsetHeight];
    const px = Math.max(half + 6, Math.min(W - 6 - half, X(i)));
    spot.firstChild.style.translate = `${px - X(i)}px`;
    // 下に出す。凡例に隠れるか、つながるページの点や地区の札を多く隠すときは、上に
    const [below, above] = [Y(i) + 17, Y(i) - 17 - tall].map(top => [px - half, top, px + half, top + tall]);
    const at = canvas.getBoundingClientRect();
    const hides = box => covers.some(c => (r => r.left - at.left < box[2] && r.right - at.left > box[0] && r.top - at.top < box[3] && r.bottom - at.top > box[1])(c.getBoundingClientRect()));
    const shut = box => posts.filter(({ box: b }) => b[0] < box[2] && b[2] > box[0] && b[1] < box[3] && b[3] > box[1]).length;
    const cost = box => (box[1] < roof || box[3] > H || hides(box) ? 99 : 0) + shut(box) + (level ? [...level.keys()].filter(j => j !== i && X(j) > box[0] - 4 && X(j) < box[2] + 4 && Y(j) > box[1] - 4 && Y(j) < box[3] + 4).length : 0);
    const up = cost(above) < cost(below);
    const box = up ? above : below;
    spot.classList.toggle('up', up);
    const mute = text === '現在地' && shut(box) > 0;  // 地区の札を隠すくらいなら、朱の印だけにする(題名は、図の外に出ている)
    spot.classList.toggle('mute', mute);
    return mute ? null : box;
  }

  // -------------------------------------------------------------- 操作

  /** いちばん近いページ。全部を見ても、1 万ページで 0.1 ms もかからない。 */
  function pageAt(px, py, most) {
    let best = most ** 2;
    let found = -1;
    for (let i = 0; i < t.rows.length; i += 1) {
      const d = (X(i) - px) ** 2 + (Y(i) - py) ** 2;
      if (d < best && there(i)) [best, found] = [d, i];
    }
    return found;
  }
  const place = event => {
    const box = canvas.getBoundingClientRect();
    return [event.clientX - box.left, event.clientY - box.top];
  };
  const pointers = new Map();
  let dragged = 0;
  const point = i => {
    if (i === hover) return;
    hover = i;
    ask();
  };
  const told = () => {
    clearTimeout(told.timer);
    told.timer = setTimeout(() => signal.aborted || say.moved(), 200);
  };

  el.addEventListener('dragstart', event => event.preventDefault());
  el.addEventListener('pointerdown', event => {
    if (still || !t || event.button) return;
    if (!pointers.size) dragged = 0;
    cancelAnimationFrame(gliding);
    pointers.set(event.pointerId, place(event));
  });
  el.addEventListener('pointermove', event => {
    if (!t) return;
    if (event.pointerType === 'mouse' && !(event.buttons & 1)) release(event);  // 図の外で離したことは、知らされない
    const old = pointers.get(event.pointerId);
    if (!old) return void (event.pointerType === 'mouse' && point(pageAt(...place(event), 14)));
    const mid = all => [0, 1].map(a => all.reduce((sum, p) => sum + p[a], 0) / all.length);
    const spread = all => Math.hypot(all[0][0] - all[1][0], all[0][1] - all[1][1]) || 1;
    const before = [...pointers.values()];
    pointers.set(event.pointerId, place(event));
    const after = [...pointers.values()];
    const [a, b] = [mid(before), mid(after)];
    dragged += Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (after.length === 2) dragged = 99;
    if (dragged <= 4) return;
    if (!el.hasPointerCapture(event.pointerId)) el.setPointerCapture(event.pointerId);  // 押しただけのときは、リンクのままにしておく
    el.classList.add('held');
    hover = -1;
    view.x += b[0] - a[0];
    view.y += b[1] - a[1];
    if (after.length === 2) zoom(spread(after) / spread(before), ...b);
    hold();
    ask();
    told();
  });
  const release = event => {
    pointers.delete(event.pointerId);
    if (!pointers.size) el.classList.remove('held');
  };
  el.addEventListener('pointerup', release);
  el.addEventListener('pointercancel', release);
  el.addEventListener('pointerleave', () => pointers.size || point(-1));
  el.addEventListener('click', event => {
    if (!t || (event.detail === 0 && event.target.closest('a'))) return;  // キーで押したリンクは、そのまま開く
    if (dragged > 4) return event.preventDefault();
    say.press(pageAt(...place(event), event.pointerType === 'touch' ? 22 : 14), event);
  });
  if (!still) el.addEventListener('wheel', event => {
    if (!t) return;
    event.preventDefault();
    cancelAnimationFrame(gliding);
    const step = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? H : 1);
    zoom(Math.exp(-Math.max(-100, Math.min(100, step)) * (event.ctrlKey ? 0.01 : 0.0022)), ...place(event));
    hold();
    ask();
    told();
  }, { passive: false });
  el.addEventListener('keydown', event => {
    if (still || !t || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === 'Escape' && picked >= 0) return say.press(-1, event);
    const move = KEYS[event.key];
    if (!move) return;
    event.preventDefault();
    go(move);
  });
  const go = name => {
    glide(moves[name]);
    told();
  };

  // -------------------------------------------------------------- 大きさと配色

  const watch = new ResizeObserver(([entry]) => {
    const exact = entry.devicePixelContentBoxSize?.[0];
    const { width, height } = entry.contentRect;
    if (!width || !height) return;  // 画面から外されたとき。見える範囲の覚えを、0 で割って壊さない
    const [w, tall, all] = [W, H, W && t && full()];
    [W, H] = [width, height];
    D = exact ? exact.inlineSize / W : devicePixelRatio;
    for (const c of [canvas, base, words]) {
      c.width = Math.round(W * D);
      c.height = Math.round(H * D);
    }
    color ?? inks();
    if (!t) return;
    whole = fitted();
    if (start) {
      cancelAnimationFrame(gliding);
      start();
      start = null;
    } else {
      if (all) Object.assign(view, aim(t.box));
      else Object.assign(view, { x: view.x + (W - w) / 2, y: view.y + (H - tall) / 2 });
    }
    drawn = null;
    draw();  // 大きさを変えると絵が消えるので、その場で描く
    told();
  });
  watch.observe(canvas, 'devicePixelContentBoxSize' in ResizeObserverEntry.prototype ? { box: 'device-pixel-content-box' } : {});
  signal.addEventListener('abort', () => watch.disconnect());
  const repaint = () => {
    inks();
    redraw();
  };
  addEventListener('look', repaint, { signal });
  for (const q of ['(prefers-color-scheme: dark)', '(forced-colors: active)', '(prefers-contrast: more)']) matchMedia(q).addEventListener('change', repaint, { signal });
  document.fonts?.ready.then(() => signal.aborted || !color || repaint());

  return {
    el, go,
    get town() { return t; },
    get ready() { return Boolean(t && W); },
    /** 町を入れ替える。first は、見える範囲の決め方(無ければ、いまのまま)。 */
    show(found, first) {
      t = prepare(found);
      picked = hover = -1;
      look = { tint: Uint8Array.from(found.rows, r => r.zone), on: null, gone: null, ties: [], grounds: found.way ? null : name => wiki.zones.get(name) ?? 0 };
      const run = () => {
        whole = fitted();
        first?.();
        hold();
      };
      if (W) run();
      else start = run;
      redraw();
      told();
    },
    /** 見せ方: tint(ページごとの色の番号)、on(条件に当たったか)、gone(まだ無い)、ties(重ねる線)、grounds(地区の名前 → 色の番号)。 */
    paint(next) {
      look = { ...look, ...next };
      if (hover >= 0 && !there(hover)) hover = -1;
      redraw();
    },
    pick(i, steps = depth) {
      depth = steps;
      picked = i;
      ask();
    },
    /** 図の上の端に重ねた札の高さ。 */
    set roof(high) {
      if (roof === high) return;
      const all = t && full();
      roof = high;
      if (all) Object.assign(view, aim(t.box));  // 全体を出しているときは、全体のまま
      else if (picked >= 0 && W && !inside(picked, 30)) view.y += Math.max(0, roof + 60 - Y(picked));
      redraw();
      if (t && W) told();
    },
    /** そのページを真ん中に。つながるページが、なるべく入る広さに。ただし、いちばん近いリンク先が、現在地の印に隠れない大きさにはする。 */
    centre(i) {
      const close = Math.min(...t.out[i].map(j => Math.hypot(t.at[2 * j] - t.at[2 * i], t.at[2 * j + 1] - t.at[2 * i + 1])));
      const far = Math.max(...t.near[i].map(j => Math.max(Math.abs(t.at[2 * j] - t.at[2 * i]) / (W / 2 - 24), Math.abs(t.at[2 * j + 1] - t.at[2 * i + 1]) / (H / 2 - 24))), 0);
      const k = Math.max(Math.min(1.3, Math.max(0.62, far ? 1 / far : 0)), Math.min(2, 30 / close));
      Object.assign(view, { k, x: W / 2 - k * t.at[2 * i], y: H / 2 - k * t.at[2 * i + 1] });
    },
    point,
    /** そのページ(いくつでも)が見えるようにする。もう見えていれば、動かさない。 */
    reveal(list, always = false, smooth = true) {
      const some = list.filter(i => i >= 0);
      if (!W || !some.length || (!always && some.every(i => inside(i, 40)))) return;  // まだ画面に無いときは、show の first が決める
      const change = () => some.length === 1 ? Object.assign(view, { k: Math.max(view.k, 1.5 * whole, 1.1) }, (k => ({ x: W / 2 - k * t.at[2 * some[0]], y: (roof + H) / 2 - k * t.at[2 * some[0] + 1] }))(Math.max(view.k, 1.5 * whole, 1.1))) : frame(around(some), 2.5);
      if (smooth) glide(change);
      else change();
      ask();
      told();
    },
    /** 見えているページの番号。つながりの多い順。 */
    seen: () => !t || !W ? [] : t.order.filter(i => there(i) && plain(i) && inside(i)),
    neighbours: i => t.near[i],
    /** 見える範囲の覚え。画面の大きさが違っても、同じ所が真ん中に来る。 */
    get place() { return { k: view.k, x: (W / 2 - view.x) / view.k, y: (H / 2 - view.y) / view.k }; },
    set place({ k, x, y }) {
      Object.assign(view, { k, x: W / 2 - k * x, y: H / 2 - k * y });
      redraw();
    },
    fit: () => frame(t.box),
    /** いま見えている絵を、画像にする。 */
    picture: () => new Promise(done => {
      draw();
      if (flag) {  // 選んだページの札は、図の上に重ねたリンクなので、絵にも写す
        const [l, u, r, d] = flag;
        ctx.fillStyle = color.here;
        ctx.beginPath();
        ctx.roundRect(l, u, r - l, d - u, 4);
        ctx.fill();
        Object.assign(ctx, { font: `700 14px ${face}`, textAlign: 'center', textBaseline: 'middle', fillStyle: color.face });
        ctx.fillText(spot.textContent, (l + r) / 2, (u + d) / 2, r - l - 12);
      }
      canvas.toBlob(done, 'image/png');
    }),
  };
}

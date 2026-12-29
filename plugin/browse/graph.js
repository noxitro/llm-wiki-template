// グラフの絵と操作。net.js の並べた点と線を描き、動かし、どのページを指しているかを答える。
//
// 絵は 2 枚を裏で描いておく: 点と線、名前。画面を動かしている間はそれをずらすだけにする(1 万ページでも、引っかからない)。
// 触れたか選んだときは、その上に薄い幕を掛け、隣だけをもう一度描く。点の上には本物のリンクを 1 つ重ねるので、Ctrl を押しながら開くことも、右クリックもできる。
//
// 入口の縮小(still)と、ページの横のまわりのグラフ(me)も、これで描く。

import { bare, h } from './dom.js';
import { pageUrl } from './store.js';

const INKS = ['ink', 'soft', 'here', 'act', 'paper', 'tie', 'link'];
const FEW = 1500;      // これより少なければ、動かしている間も、毎回描き直す
const NAMES = 160;     // 一度に出す、ページの名前の数
const NEAR = 24;       // 指したときに出す、隣の名前の数
const SPACE = 24;      // 全体を出すときの、まわりの余白
const VEIL = 140;      // 幕が掛かり終わるまでの時間
const KEYS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', '+': 'in', ';': 'in', '=': 'in', '-': 'out', 0: 'fit' };
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const cut = (text, most) => {  // 図の上の名前。全部は、指したときと一覧に出る。半角は 0.5 字に数える
  let wide = 0;
  for (let i = 0; i < text.length; i += 1) if ((wide += text.charCodeAt(i) < 0x2e80 ? 0.55 : 1) > most) return `${text.slice(0, i).trimEnd()}…`;
  return text;
};
const smooth = (value, from, to) => Math.max(0, Math.min(1, (value - from) / (to - from)));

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
 * covers は、図に重ねて置いた部品。foot は、そのうち下の端にあるもので、全体を出すときに、その分を空ける。still は、動かさない縮小のときの、図の説明。label は、動かせる図の説明。short は、名前の長さ(全角の字の数)。
 */
export function graph(say, signal, { covers = [], foot = null, still = '', label = 'グラフ', short = 20 } = {}) {
  const canvas = h('canvas', { 'aria-hidden': 'true' });
  const spot = h('a', { class: 'spot', href: '#', hidden: true, tabindex: -1 }, h('span'));
  const probes = h('div', { class: 'inks', 'aria-hidden': 'true' }, Array.from({ length: 9 }, (_, i) => h('i', { class: `z${i}` })), INKS.map(name => h('i', { class: `ink-${name}` })));
  const el = h('div', still ? { class: 'board still', role: 'img', 'aria-label': still } : { class: 'board', role: 'group', tabindex: 0, 'aria-label': `${label}。矢印キーで動かし、+ と - で拡大と縮小、0 で全体` }, canvas, probes, spot);
  const ctx = canvas.getContext('2d');
  const [base, words] = [document.createElement('canvas'), document.createElement('canvas')];
  const [under, over] = [base.getContext('2d'), words.getContext('2d')];
  const view = { k: 1, x: 0, y: 0 };  // 画面 = 図 × k + (x, y)
  const wide = new Map();             // 書体と文字 → 幅
  let t = null;        // グラフ(net.js の返すもの)に、描く前に 1 回だけ計算したものを足した組
  let look = { tint: null, hollow: null, on: null, gone: null, size: 1, width: 1, text: 1, arrows: false };
  let color = null;
  let face = 'sans-serif';
  let [W, H, D] = [0, 0, 1];
  let picked = -1;
  let depth = 1;
  let hover = -1;
  let held = -1;       // つまんでいる点
  let auto = true;     // 全体を出したままか。人が動かすまでは、形が変わっても、全体が入るように付いていく
  let drawn = null;    // 裏の絵を描いたときの view
  let queued = 0;
  let calmed = 0;
  let start = null;    // 大きさが決まったら、最初にすること
  let [veil, lit, last] = [0, -1, 0];  // 幕の濃さ、幕の上に出している点、前に描いた時刻

  // -------------------------------------------------------------- 用意

  function inks() {
    const of = i => getComputedStyle(probes.children[i]).color;
    color = { dot: Array.from({ length: 9 }, (_, i) => of(i)), ...Object.fromEntries(INKS.map((name, i) => [name, of(9 + i)])) };
    face = getComputedStyle(el).fontFamily;
    wide.clear();
  }

  function prepare(found) {
    const degree = found.near.map(n => n.size);
    const places = new Map();
    found.groups.forEach((name, i) => places.has(name) ? places.get(name).push(i) : places.set(name, [i]));
    const pairs = new Set();
    for (let e = 0; e < found.link.length; e += 2) pairs.add(found.link[e] * found.rows.length + found.link[e + 1]);
    return { ...found, pairs, me: found.me ?? -1, size: Float32Array.from(degree, d => Math.min(3.1 * (1 + 0.27 * Math.sqrt(d)), 12)), order: [...degree.keys()].sort((a, b) => degree[b] - degree[a] || a - b),
      places: [...places].filter(([name]) => name).map(([name, list]) => ({ name: name.split('/').at(-1), list })).sort((a, b) => b.list.length - a.list.length), names: found.rows.map(r => cut(bare(r.title), short)) };
  }

  // -------------------------------------------------------------- 見える範囲

  const at = () => t.made.at;
  let turn = 0;        // 縦長の画面では、縦と横を入れ替えて出す(並べた形は、横長なので)
  const X = i => at()[2 * i + turn] * view.k + view.x;
  const Y = i => at()[2 * i + 1 - turn] * view.k + view.y;
  const inside = (i, edge = 0) => X(i) > edge && X(i) < W - edge && Y(i) > edge && Y(i) < H - edge;
  const there = i => !look.gone?.[i];
  const plain = i => !look.on || Boolean(look.on[i]);  // 条件に当たっているか(条件が無ければ、全部)

  /** 点の全部(か、その一部)が入る四角。 */
  function box(list = null, edge = 12) {
    const q = [Infinity, Infinity, -Infinity, -Infinity];
    const add = i => {
      const [x, y] = [at()[2 * i + turn], at()[2 * i + 1 - turn]];
      q[0] = Math.min(q[0], x - edge); q[1] = Math.min(q[1], y - edge); q[2] = Math.max(q[2], x + edge); q[3] = Math.max(q[3], y + edge);
    };
    if (list) list.forEach(add);
    else for (let i = 0; i < t.rows.length; i += 1) if (there(i)) add(i);
    return q[0] === Infinity ? [-100, -100, 100, 100] : q;
  }

  /** その四角が、全部入るように。 */
  function aim([x0, y0, x1, y1], most = still ? 2.2 : 3) {
    const space = Math.min(SPACE, W / 12, H / 12);
    const tall = H - Math.min(H / 3, foot ? foot.offsetHeight : 0);
    const k = Math.min(most, (W - 2 * space) / Math.max(1, x1 - x0), (tall - 2 * space) / Math.max(1, y1 - y0));
    return { k, x: W / 2 - k * (x0 + x1) / 2, y: tall / 2 - k * (y0 + y1) / 2 };
  }
  const whole = () => aim(box(), 3).k;

  function zoom(f, x = W / 2, y = H / 2) {
    const k = Math.min(Math.max(view.k * f, 0.5 * whole()), 12);
    view.x = x - (x - view.x) * k / view.k;
    view.y = y - (y - view.y) * k / view.k;
    view.k = k;
  }

  /** 図が、画面の外へ行ってしまわないように。 */
  function hold() {
    const [x0, y0, x1, y1] = box();
    view.x = Math.min(W - 60 - x0 * view.k, Math.max(60 - x1 * view.k, view.x));
    view.y = Math.min(H - 60 - y0 * view.k, Math.max(60 - y1 * view.k, view.y));
  }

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
    in: () => zoom(1.5), out: () => zoom(1 / 1.5), fit: () => Object.assign(view, aim(box())),
    left: () => { view.x += W / 5; }, right: () => { view.x -= W / 5; }, up: () => { view.y += H / 5; }, down: () => { view.y -= H / 5; },
  };

  // -------------------------------------------------------------- 裏の絵

  const least = () => t.rows.length <= 400 ? (still ? 2 : 2.6) : still ? 0.7 : 1;  // 点の、いちばん小さい大きさ
  const reach = i => Math.max(t.size[i] * look.size * view.k * (view.k > 1 ? view.k ** -0.55 : 1), least());  // 寄ったときは、間隔ほどには大きくしない

  function paint() {
    const c = under;
    const { k, x, y } = view;
    c.setTransform(D, 0, 0, D, 0, 0);
    c.fillStyle = color.paper;
    c.fillRect(0, 0, W, H);
    c.lineCap = 'round';
    const p = at();
    // 100 本ごとに区切る。長すぎる 1 本の path にすると、かえって遅い
    const lines = (list, ink, width, alpha, wanted) => {
      c.strokeStyle = ink;
      c.lineWidth = Math.max(1 / D, width * look.width);
      c.globalAlpha = alpha;
      c.beginPath();
      let n = 0;
      for (let e = 0; e < list.length; e += 2) {
        const [i, j] = [list[e], list[e + 1]];
        if (!there(i) || !there(j) || (plain(i) && plain(j)) !== wanted) continue;
        const [ax, ay, bx, by] = [p[2 * i + turn] * k + x, p[2 * i + 1 - turn] * k + y, p[2 * j + turn] * k + x, p[2 * j + 1 - turn] * k + y];
        if ((ax < 0 && bx < 0) || (ax > W && bx > W) || (ay < 0 && by < 0) || (ay > H && by > H)) continue;
        c.moveTo(ax, ay);
        c.lineTo(bx, by);
        if ((n += 1) % 100 === 0) {
          c.stroke();
          c.beginPath();
        }
      }
      c.stroke();
      c.globalAlpha = 1;
    };
    const pale = (list, most, least) => Math.max(least, Math.min(most, 25 / Math.sqrt(list.length / 2) * Math.max(1, k)));  // 線が多いほど薄く。引いて見ているときに、塗りつぶさない
    for (const wanted of look.on ? [false, true] : [true]) {
      const weak = wanted ? 1 : 0.2;
      lines(t.ties, color.tie, 1, pale(t.ties, still ? 0.5 : 0.65, 0.1) * weak, wanted);
      lines(t.link, color.link, Math.max(1, Math.min(1.7, 1.3 * k)), pale(t.link, 0.95, 0.25) * weak, wanted);
    }
    if (look.arrows && k > 0.8) {
      c.fillStyle = color.link;
      for (let e = 0; e < t.link.length; e += 2) if (there(t.link[e]) && there(t.link[e + 1]) && plain(t.link[e]) && plain(t.link[e + 1])) arrow(c, t.link[e], t.link[e + 1], 5);
    }
    dots(c, i => !plain(i), 0.18);
    dots(c, plain, 1);
    names(over);
    drawn = { ...view };
  }

  function dots(c, which, alpha) {
    const groups = Array.from({ length: 18 }, () => []);  // 色 × 中が抜けているか
    for (let i = 0; i < t.rows.length; i += 1) if (there(i) && which(i) && inside(i, -14)) groups[look.tint[i] + (look.hollow?.[i] ? 9 : 0)].push(i);
    c.globalAlpha = alpha;
    groups.forEach((list, g) => {
      if (!list.length) return;
      c.beginPath();
      for (const i of list) {
        const r = Math.max(0.5, reach(i) - (g > 8 ? 0.9 : 0));
        c.moveTo(X(i) + r, Y(i));
        c.arc(X(i), Y(i), r, 0, 7);
      }
      c.fillStyle = g > 8 ? color.paper : color.dot[g];
      c.fill();
      if (g < 9) return;
      c.strokeStyle = color.dot[g - 9];
      c.lineWidth = 1.8;
      c.stroke();
    });
    c.globalAlpha = 1;
  }

  /** 線の先の矢じり。相手の点の縁に付ける。 */
  function arrow(c, i, j, size) {
    const angle = Math.atan2(Y(j) - Y(i), X(j) - X(i));
    const r = reach(j) + 1;
    const [px, py] = [X(j) - r * Math.cos(angle), Y(j) - r * Math.sin(angle)];
    c.beginPath();
    c.moveTo(px, py);
    for (const a of [2.7, -2.7]) c.lineTo(px + 1.4 * size * Math.cos(angle + a), py + 1.4 * size * Math.sin(angle + a));
    c.fill();
  }

  /** 引いて見たときは話題の名前、寄ると、つながりの多い順に題名。点・部品・ほかの名前と重ならない所にだけ置く。 */
  function names(c) {
    c.setTransform(D, 0, 0, D, 0, 0);
    c.clearRect(0, 0, W, H);
    const taken = covered();
    const near = view.k * look.text;
    pen(c);
    const far = 1 - smooth(near, 2.4, 3.2);
    if (far) {
      c.globalAlpha = far;
      c.font = `600 ${still ? 12 : 14}px ${face}`;
      for (const { name, list } of t.places) {
        const some = list.filter(i => there(i) && plain(i));
        if (!some.length || (still && some.length < 3)) continue;
        const [x0, y0, x1, y1] = box(some, 0);
        const [px, top, low] = [(x0 + x1) / 2 * view.k + view.x, y0 * view.k + view.y - 14, y1 * view.k + view.y + 14];
        if (x1 * view.k + view.x < 0 || x0 * view.k + view.x > W || low < 0 || top > H) continue;
        const [ax, ay] = some.reduce(([sx, sy], i) => [sx + X(i) / some.length, sy + Y(i) / some.length], [0, 0]);
        write(c, taken, cut(name, 24), [[px, Math.max(12, top)], [px, low], [ax, ay], [ax, ay - 18], [ax, ay + 18]]);
      }
    }
    const few = look.on && look.on.reduce((sum, v) => sum + v, 0) <= 40;
    const shown = still ? 0 : t.me >= 0 || few ? 1 : smooth(near, 1.9, 2.6);
    if (shown) {
      for (let i = 0; i < t.rows.length; i += 1) if (there(i) && plain(i) && inside(i)) taken.take(dotBox(i));
      c.globalAlpha = shown;
      c.font = `12px ${face}`;
      let n = 0;
      for (const i of t.order) if (i !== t.me && there(i) && plain(i) && inside(i) && write(c, taken, t.names[i], sides(i, measure(c, t.names[i]))) && (n += 1) >= NAMES) break;
    }
    c.globalAlpha = 1;
  }

  const covered = () => {
    const taken = room();
    const { left, top } = canvas.getBoundingClientRect();
    for (const cover of covers) taken.take((r => [r.left - left, r.top - top, r.right - left, r.bottom - top])(cover.getBoundingClientRect()));
    return taken;
  };
  const dotBox = (i, more = 1) => [X(i) - reach(i) - more, Y(i) - reach(i) - more, X(i) + reach(i) + more, Y(i) + reach(i) + more];
  /** 点の名前を置く所の候補: 下・上・右・左。 */
  function sides(i, w) {
    const r = reach(i);
    return [[X(i), Y(i) + r + 10], [X(i), Y(i) - r - 10], [X(i) + r + 6 + w / 2, Y(i)], [X(i) - r - 6 - w / 2, Y(i)]];
  }

  /** 候補の中の、初めの空いている所に書く。どこも空いていなければ、書かない。 */
  function write(c, taken, text, places) {
    const half = measure(c, text) / 2 + 2;
    for (const [px, py] of places) {
      if (px + half < 0 || px - half > W || py < 0 || py > H) continue;
      const mid = 2 * half + 8 > W ? W / 2 : Math.max(half + 4, Math.min(W - half - 4, px));  // 端で切れないように
      const box = [mid - half, py - 8, mid + half, py + 8];
      if (!taken.free(box)) continue;
      taken.take(box);
      c.strokeText(text, mid, py);
      c.fillText(text, mid, py);
      return true;
    }
    return false;
  }

  function measure(c, text) {
    const key = c.font + text;
    if (!wide.has(key)) wide.set(key, c.measureText(text).width);
    return wide.get(key);
  }

  const pen = c => Object.assign(c, { textAlign: 'center', textBaseline: 'middle', lineJoin: 'round', lineWidth: 4, strokeStyle: color.paper, fillStyle: color.ink });

  // -------------------------------------------------------------- 上の絵

  /** 幕を掛けて、その点と、つながる点だけを、もう一度描く。 */
  function focus(i, steps) {
    const c = ctx;
    const level = new Map([[i, 0]]);
    for (const [j, n] of level) if (n < steps) for (const q of t.near[j].keys()) if (!level.has(q) && there(q)) level.set(q, n + 1);  // Map は、足しながら順に見られる
    c.globalAlpha = 0.86 * veil;
    c.fillStyle = color.paper;
    c.fillRect(0, 0, W, H);
    c.globalAlpha = veil;
    c.lineCap = 'round';
    for (const [j, n] of level) {
      if (n >= steps) continue;
      for (const [q, kinds] of t.near[j]) {
        if (!level.has(q) || (level.get(q) <= n && q > j) || !there(q)) continue;
        const linked = kinds.includes('link');
        const mine = j === i;
        c.beginPath();
        c.moveTo(X(j), Y(j));
        c.lineTo(X(q), Y(q));
        c.strokeStyle = mine && linked ? color.here : linked ? color.link : color.tie;
        c.lineWidth = (linked ? 2 : mine ? 1.4 : 1) * look.width;
        c.stroke();
        if (!linked) continue;
        c.fillStyle = c.strokeStyle;
        const size = t.rows.length;
        if (t.pairs.has(j * size + q)) arrow(c, j, q, 5);
        if (t.pairs.has(q * size + j)) arrow(c, q, j, 5);
      }
    }
    const members = new Set(level.keys());
    dots(c, j => members.has(j), veil);
    c.globalAlpha = veil;
    ring(i);
    const taken = covered();
    for (const j of members) if (inside(j)) taken.take(dotBox(j));
    const flag = tag(hover >= 0 ? hover : held >= 0 ? held : picked, members);
    if (flag) taken.take(flag);
    pen(c);
    c.font = `12px ${face}`;
    c.globalAlpha = veil;
    let n = 0;
    for (const j of members) if (j !== i && j !== t.me && inside(j) && write(c, taken, t.names[j], sides(j, measure(c, t.names[j]))) && (n += 1) >= NEAR) break;
    c.globalAlpha = 1;
  }

  /** いま居る所の輪。 */
  function ring(i) {
    ctx.beginPath();
    ctx.arc(X(i), Y(i), reach(i) + 3.5, 0, 7);
    ctx.strokeStyle = color.here;
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  const live = () => held >= 0 ? held : hover >= 0 ? hover : picked;

  function draw(time = performance.now()) {
    queued = 0;
    if (!t || !W || signal.aborted) return;
    const moved = () => drawn.k !== view.k || drawn.x !== view.x || drawn.y !== view.y;
    if (!drawn || (moved() && t.rows.length <= FEW)) paint();
    const f = view.k / drawn.k;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = color.paper;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    // 幕。指した点が替わる間は、掛けたままにする
    const i = live();
    const goal = i >= 0 && there(i) ? 1 : 0;
    if (goal) lit = i;
    if (veil !== goal) {
      const step = calm.matches ? 1 : Math.min(50, time - last) / VEIL;
      veil = goal ? Math.min(1, veil + step) : Math.max(0, veil - step);
      if (veil !== goal) ask();
    }
    last = time;
    ctx.setTransform(f, 0, 0, f, D * (view.x - drawn.x * f), D * (view.y - drawn.y * f));
    ctx.drawImage(base, 0, 0);
    ctx.globalAlpha = 1 - veil;
    if (veil < 1) ctx.drawImage(words, 0, 0);
    ctx.globalAlpha = 1;
    ctx.setTransform(D, 0, 0, D, 0, 0);
    if (t.me >= 0) ring(t.me);
    if (veil && lit >= 0 && there(lit)) focus(lit, lit === picked ? depth : 1);
    if (!goal) spot.hidden = true;
    if (t.me >= 0 && lit !== t.me) ring(t.me);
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

  /** 指している点(無ければ、選んだ点)の上に置く、本物のリンクと題名。題名の四角を返す。 */
  function tag(i, members) {
    spot.hidden = i < 0 || !there(i) || !inside(i);
    if (spot.hidden) return null;
    const row = t.rows[i];
    const me = i === picked || i === t.me;
    const name = spot.firstChild;
    const text = i === t.me ? 'このページ' : i === picked ? cut(bare(row.title), 28) : bare(row.title);  // 選んだページの題名は、右の欄に全部出ている
    if (name.textContent !== text) name.textContent = text;
    spot.href = pageUrl(row.path);
    spot.classList.toggle('me', me);
    spot.style.translate = `${X(i)}px ${Y(i)}px`;
    name.style.maxInlineSize = `${Math.min(320, W - 12)}px`;
    const [half, tall] = [name.offsetWidth / 2, name.offsetHeight];
    const px = Math.max(half + 6, Math.min(W - 6 - half, X(i)));
    name.style.translate = `${px - X(i)}px`;
    // 下に出す。部品に隠れるか、つながる点を多く隠すときは、上に
    const [below, above] = [Y(i) + 15, Y(i) - 15 - tall].map(top => [px - half, top, px + half, top + tall]);
    const place = canvas.getBoundingClientRect();
    const hides = b => covers.some(c => (r => r.left - place.left < b[2] && r.right - place.left > b[0] && r.top - place.top < b[3] && r.bottom - place.top > b[1])(c.getBoundingClientRect()));
    const cost = b => (b[1] < 0 || b[3] > H || hides(b) ? 99 : 0) + [...members].filter(j => j !== i && X(j) > b[0] - 4 && X(j) < b[2] + 4 && Y(j) > b[1] - 4 && Y(j) < b[3] + 4).length;
    const up = cost(above) < cost(below);
    spot.classList.toggle('up', up);
    return up ? above : below;
  }

  // -------------------------------------------------------------- 操作

  /** いちばん近い点。全部を見ても、1 万ページで 0.1 ms もかからない。 */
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
  let grip = -1;  // 押した所にある点。引き始めたら、つまむ
  const point = i => {
    if (i === hover) return;
    hover = i;
    el.classList.toggle('over', i >= 0);
    ask();
  };
  const told = () => {
    clearTimeout(told.timer);
    told.timer = setTimeout(() => signal.aborted || say.moved(), 200);
  };

  el.addEventListener('dragstart', event => event.preventDefault());
  el.addEventListener('pointerdown', event => {
    if (still || !t || event.button) return;
    if (!pointers.size) {
      dragged = 0;
      grip = pageAt(...place(event), event.pointerType === 'touch' ? 18 : 12);
    }
    cancelAnimationFrame(gliding);
    pointers.set(event.pointerId, place(event));
  });
  el.addEventListener('pointermove', event => {
    if (!t || still) return;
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
    auto = false;
    if (grip >= 0 && after.length === 1) {
      held = grip;
      const to = [(b[0] - view.x) / view.k, (b[1] - view.y) / view.k];
      t.made.send({ hold: [held, to[turn], to[1 - turn]] });
      return ask();
    }
    drop();
    hover = -1;
    view.x += b[0] - a[0];
    view.y += b[1] - a[1];
    if (after.length === 2) zoom(spread(after) / spread(before), ...b);
    hold();
    ask();
    told();
  });
  const drop = () => {
    if (held >= 0) t.made.send({ hold: [-1] });
    held = grip = -1;
  };
  const release = event => {
    pointers.delete(event.pointerId);
    if (pointers.size) return;
    el.classList.remove('held');
    if (held >= 0) told();
    drop();
  };
  el.addEventListener('pointerup', release);
  el.addEventListener('pointercancel', release);
  el.addEventListener('pointerleave', () => pointers.size || point(-1));
  el.addEventListener('click', event => {
    if (!t || still || (event.detail === 0 && event.target.closest('a'))) return;  // キーで押したリンクは、そのまま開く
    if (dragged > 4) return event.preventDefault();
    say.press(pageAt(...place(event), event.pointerType === 'touch' ? 22 : 14), event);
  });
  if (!still) el.addEventListener('wheel', event => {
    if (!t) return;
    event.preventDefault();
    cancelAnimationFrame(gliding);
    auto = false;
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
    auto = name === 'fit';
    glide(moves[name]);
    told();
  };

  // -------------------------------------------------------------- 大きさと配色

  const watch = new ResizeObserver(([entry]) => {
    const exact = entry.devicePixelContentBoxSize?.[0];
    const { width, height } = entry.contentRect;
    if (!width || !height) return;  // 画面から外されたとき。見える範囲の覚えを、0 で割って壊さない
    const [w, tall] = [W, H];
    [W, H] = [width, height];
    turn = H > 1.25 * W ? 1 : 0;
    D = exact ? exact.inlineSize / W : devicePixelRatio;
    for (const c of [canvas, base, words]) {
      c.width = Math.round(W * D);
      c.height = Math.round(H * D);
    }
    color ?? inks();
    if (!t) return;
    if (start) {
      cancelAnimationFrame(gliding);
      start();
      start = null;
    } else if (auto) moves.fit();
    else Object.assign(view, { x: view.x + (W - w) / 2, y: view.y + (H - tall) / 2 });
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

  /** 点が動いたとき。 */
  function tick(made) {
    if (made !== t?.made || !W) return;
    if (auto && held < 0) {
      const to = aim(box());
      const f = made.still || calm.matches ? 1 : 0.25;
      for (const key of ['k', 'x', 'y']) view[key] += (to[key] - view[key]) * f;
    }
    redraw();
    if (made.still) told();
  }

  return {
    el, go, point,
    get net() { return t; },
    get ready() { return Boolean(t && W); },
    /** グラフを入れ替える。first は、見える範囲の決め方(無ければ、いまのまま)。 */
    show(found, first) {
      const same = t?.made === found.made;
      t = prepare(found);
      if (!same) {
        picked = hover = held = lit = -1;
        veil = 0;
        look = { ...look, tint: Uint8Array.from(found.rows, r => r.zone), hollow: null, on: null, gone: null };
        found.made.listen(() => tick(found.made), signal);
      }
      const run = () => {
        first?.();
        hold();
      };
      if (W) run();
      else start = run;
      redraw();
      told();
    },
    /** 見せ方: tint(点ごとの色の番号)、hollow(中を抜くか)、on(条件に当たったか)、gone(出さない)、size・width・text・arrows。 */
    paint(next) {
      look = { ...look, ...next };
      if (hover >= 0 && !there(hover)) hover = -1;
      if (auto && W && t && next.gone !== undefined) moves.fit();
      redraw();
    },
    pick(i, steps = depth) {
      depth = steps;
      picked = i;
      ask();
    },
    /** その点(いくつでも)が見えるようにする。もう見えていれば、動かさない。 */
    reveal(list, always = false, gently = true) {
      const some = list.filter(i => i >= 0);
      if (!W || !some.length || (!always && some.every(i => inside(i, 40)))) return;  // まだ画面に無いときは、show の first が決める
      auto = false;
      const change = () => Object.assign(view, aim(box(some, 30), some.length === 1 ? Math.max(view.k, 2.2) : 2.6));
      if (gently) glide(change);
      else change();
      ask();
      told();
    },
    /** 見えている点の番号。つながりの多い順。 */
    seen: () => !t || !W ? [] : t.order.filter(i => there(i) && plain(i) && inside(i)),
    /** 見える範囲の覚え。画面の大きさが違っても、同じ所が真ん中に来る。全体を出しているときは、null。 */
    get place() { return auto ? null : { k: view.k, x: (W / 2 - view.x) / view.k, y: (H / 2 - view.y) / view.k }; },
    set place(to) {
      auto = !to;
      if (to) Object.assign(view, { k: to.k, x: W / 2 - to.k * to.x, y: H / 2 - to.k * to.y });
      else moves.fit();
      redraw();
    },
    fit() {
      auto = true;
      moves.fit();
    },
    /** いま見えている絵を、画像にする。選んだ点の題名は、図の上に重ねたリンクなので、絵にも写す。 */
    picture: () => new Promise(done => {
      draw();
      if (!spot.hidden) {
        const [a, b] = [canvas.getBoundingClientRect(), spot.firstChild.getBoundingClientRect()];
        ctx.fillStyle = color.act;
        ctx.beginPath();
        ctx.roundRect(b.left - a.left, b.top - a.top, b.width, b.height, 6);
        ctx.fill();
        Object.assign(ctx, { font: `600 13px ${face}`, textAlign: 'center', textBaseline: 'middle', fillStyle: '#fff' });
        ctx.fillText(spot.textContent, (b.left + b.right) / 2 - a.left, (b.top + b.bottom) / 2 - a.top, b.width - 12);
      }
      canvas.toBlob(done, 'image/png');
      ask();
    }),
  };
}

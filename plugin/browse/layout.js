// ページのつながりを平面に並べる。DOM に触らないので、ページの中でも Worker でも Node でも動く。
//
// フォルダ(scope > 話題)を円とみなし、外側の円から順に、最後にページを並べる。どの段も同じ計算(settle)を使う。
//   - 押し合うのは、同じ円の中のものどうしだけ。1 つの話題が変わっても、ほかの話題の中の形は、ほとんど変わらない
//   - 円の外とのつながりは、相手のいる側へ寄せる弱い力になる
//   - 初めの位置は、名前だけから決める。ページやフォルダが増えても、前からあるものは、ほぼ同じ所に落ち着く
// 乱数・時刻・sin・cos・pow は使わない(四則と平方根だけ)。同じ入力なら、どの PC のどのブラウザーでも、同じ形になる。

const GAP = 14;        // ページどうしの、ふつうの間隔
const STREET = 3 * GAP; // いちばん外側の円(scope)どうしの間隔
const DEEP = 4;        // これより深いフォルダは、4 段目の 1 つにまとめる(わざと深くした入力で、広さがあふれないように)
const HOME = 0.12;     // 円の中心へ戻る強さ。反発はこれに合わせて決まり、つながりの無いものも、飛んでいかずに円の中へ均等に散る
const SPRING = 0.3;    // つながったものが引き合う強さ
const LEAN = 0.04;     // 円の外の相手の側へ寄せる強さ
const APART = 1.5;     // 重なりを 1 回でどれだけ直すか(重なった相手の数で割った平均に掛ける)
const CROWD = 0.4;     // つながりの多いページの周りを、詰まらせないように空ける強さ
const ROOM = 1.45;     // フォルダの円の広さは、中の円の合計の何倍か(1.2 では、詰まって重なりが残る)
const KEEP = 0.6;      // 1 回ごとに残る速さ
const COOL = 0.94;     // 1 回ごとに残る熱。1 から始めると 86 回で止まる
const COLD = 0.005;
const FAR = 0.8;       // 離れた集まりを 1 つの点とみなす基準(Barnes–Hut の θ。集まりの半径 ÷ 距離)

/**
 * @param {string[]} paths  ページごとの `scope/話題/名前`。最後の `/` より前が、まとまりの名前になる
 * @param {ArrayLike<number>} links  [元, 先, 元, 先, …](paths の番号)
 * @param {number} aspect  全体の横長さ(幅 ÷ 高さ)。横 8 × 縦 6 の升目が、ほぼ正方形になる値。画面の大きさで変えると、住所も変わるので、いつも同じ値を渡す
 */
export function createLayout(paths, links, aspect = 4 / 3) {
  const count = paths.length;
  const { folders, leaves, home } = foldersOf(paths);
  const degree = new Uint32Array(count);
  for (const i of links) degree[i]++;
  const width = Float64Array.from(degree, (d) => GAP * Math.min(1 + 0.15 * Math.sqrt(d), 3));   // つながりの多いページは大きく描くので、広く取る

  // 円の大きさを、内側から外側へ決める
  for (const leaf of leaves) for (const i of leaf.pages) leaf.area += width[i] * width[i];
  for (const f of folders.toReversed()) {
    f.r = Math.sqrt(f.area / Math.PI) + GAP;
    if (f.parent) f.parent.area += ROOM * Math.PI * f.r * f.r;
  }

  // 円から円へのつながりの数と、円ごとの [根, scope, 話題, …]
  const between = new Map(), lines = leaves.map((leaf) => { const line = []; for (let f = leaf; f; f = f.parent) line.unshift(f); return line; });
  for (let e = 0; e < links.length; e += 2) {
    const a = home[links[e]], b = home[links[e + 1]], key = Math.min(a, b) * leaves.length + Math.max(a, b);
    if (a !== b) between.set(key, (between.get(key) ?? 0) + 1);
  }

  // フォルダの円を、外側の段から並べる
  for (let depth = 0; depth < (folders.at(-1)?.depth ?? 0); depth++) {
    const parents = folders.filter((f) => f.depth === depth && f.children.length), circles = parents.flatMap((f) => f.children);
    circles.forEach((f, i) => { f.i = i; });
    const wide = depth ? 1 : aspect, level = settle(parents, circles.length, { steep: wide * wide * wide, cold: 1e-8 });  // 冷めた後も、重なりが無くなるまで続ける(310 回)
    place(level, parents, (f) => f.children, (f) => 2 * f.r + (depth ? 0 : STREET), (f) => f.path, Math.sqrt(wide));
    for (const [key, weight] of between) {
      const from = lines[Math.floor(key / leaves.length)], to = lines[key % leaves.length];
      level.link(from[depth + 1]?.i, to[depth + 1]?.i, from[depth] ?? from.at(-1), to[depth] ?? to.at(-1), weight);
    }
    while (level.step());
    circles.forEach((f, i) => { f.x = level.x[i]; f.y = level.y[i]; });
  }

  // ページ。同じ円のページは、続き番号(slot)にする
  const page = Uint32Array.from(leaves.flatMap((leaf) => leaf.pages));
  const slot = new Uint32Array(count);
  page.forEach((i, s) => { slot[i] = s; });
  const level = settle(leaves, count, { crowd: CROWD });
  place(level, leaves, (leaf) => leaf.pages, (i) => width[i], (i) => paths[i], 1);
  for (let e = 0; e < links.length; e += 2) if (links[e] !== links[e + 1]) level.link(slot[links[e]], slot[links[e + 1]], leaves[home[links[e]]], leaves[home[links[e + 1]]], 1);

  // 全体の枠。中心は (0, 0) から動かさず、scope の円の広さだけから決めるので、升目に割っても、ページの番地が変わりにくい
  const tops = folders.filter((f) => f.depth === 1), R = 1.08 * Math.sqrt(tops.reduce((sum, f) => sum + (2 * f.r + STREET) * (2 * f.r + STREET), 0) / Math.PI);
  return {
    /** 中心 (0, 0) から枠の端までの、横と縦の長さ */
    half: [Math.max(R * Math.sqrt(aspect), ...tops.map((f) => Math.abs(f.x) + f.r + STREET / 2)), Math.max(R / Math.sqrt(aspect), ...tops.map((f) => Math.abs(f.y) + f.r + STREET / 2))],
    /** 見せるためのフォルダ(外側から順): path, name, depth, parent, x, y, r, pages(直下のページ) */
    folders: folders.slice(1),
    /** ページを 1 回分だけ動かす。止まっていれば false。 */
    step: level.step,
    /** ページの位置を [x0, y0, x1, y1, …] で書き出す。 */
    write(out = new Float32Array(2 * count)) {
      for (let s = 0; s < count; s++) { out[2 * page[s]] = level.x[s]; out[2 * page[s] + 1] = level.y[s]; }
      return out;
    },
    /** ページ i をつまんで (x, y) に置く。同じ円のページだけが、押されて動く。離すときは hold(-1)。 */
    hold(i, x, y) {
      level.held = i < 0 ? -1 : slot[i];
      if (i < 0) return;
      level.x[slot[i]] = x; level.y[slot[i]] = y;
      leaves[home[i]].heat = Math.max(leaves[home[i]].heat, 0.3);
    },
  };
}

/** フォルダの木。中にフォルダのあるフォルダの直下のページは、1 つの円にまとめる(leaf は、ページだけが入る円)。 */
function foldersOf(paths) {
  const byPath = new Map(), home = new Uint32Array(paths.length);
  const add = (path, name, parent) => {
    const f = { path, name, parent, depth: parent ? parent.depth + 1 : 0, children: [], pages: [], area: 0, x: 0, y: 0, r: 0, heat: 0 };
    byPath.set(path, f);
    parent?.children.push(f);
    return f;
  };
  const upper = (path) => path.slice(0, Math.max(path.lastIndexOf("/"), 0));
  const open = (path) => byPath.get(path) ?? add(path, path.slice(path.lastIndexOf("/") + 1), path ? open(upper(path)) : null);
  paths.forEach((path, i) => open(path.split("/").slice(0, -1).slice(0, DEEP).join("/")).pages.push(i));
  for (const f of [...byPath.values()]) if (f.pages.length && (f.children.length || !f.parent)) { add(`${f.path}//`, "", f).pages = f.pages; f.pages = []; }
  const byName = (a, b) => a.depth - b.depth || (a.path < b.path ? -1 : 1), folders = [...byPath.values()].sort(byName);
  for (const f of folders) f.children.sort(byName);
  const leaves = folders.filter((f) => f.pages.length);
  leaves.forEach((leaf, n) => { for (const i of leaf.pages) home[i] = n; });
  return { folders, leaves, home };
}

/** 初めの位置。親の円の中に、名前だけから決めて置く(並び順や大きさの順で決めると、1 つ増えただけで全体の形が変わる)。 */
function place(level, groups, itemsOf, widthOf, nameOf, wide) {
  let s = 0;
  for (const group of groups) {
    group.from = s; group.heat = 1;
    for (const item of itemsOf(group)) {
      const [x, y] = spot(nameOf(item));
      level.x[s] = group.x + x * group.r * wide; level.y[s] = group.y + y * group.r / wide;
      level.width[s++] = widthOf(item);
    }
    group.to = s;
  }
}

/** 名前から決まる、半径 1 の円の中の 1 点。 */
function spot(name) {
  let h = 2166136261, x, y;
  for (let i = 0; i < name.length; i++) h = Math.imul(h ^ name.charCodeAt(i), 16777619);
  const next = () => (h = (Math.imul(h, 1664525) + 1013904223) | 0) / 2147483648;
  do { x = next(); y = next(); } while (x * x + y * y > 1);
  return [x, y];
}

/** 1 段分の力学モデル。groups の円(from〜to 番)ごとに、中のものを並べる。冷めた円は計算しない。 */
function settle(groups, count, { steep = 1, crowd = 0, cold = COLD }) {
  const F = () => new Float64Array(count), x = F(), y = F(), width = F(), vx = F(), vy = F(), leanX = F(), leanY = F(), inner = F(), all = F(), friends = F();
  const ax = F(), ay = F(), ox = F(), oy = F(), hits = F();                           // 加わる力と、重なりを直す動き(重なった相手の数で割る)
  const springs = [], pushApart = repulsion(count), homeX = 2 * HOME / (1 + steep), homeY = homeX * steep;   // steep: 縦の引力 ÷ 横の引力
  const level = {
    x, y, width, held: -1,
    /** s と t(a と b の円の中)のつながり。片方がこの段に無ければ undefined。 */
    link(s, t, a, b, weight) {
      if (s !== undefined) all[s] += weight;
      if (t !== undefined) all[t] += weight;
      if (a === b) {
        if (s === t) return;
        springs.push(s, t, weight); inner[s] += weight; inner[t] += weight; friends[s]++; friends[t]++;
        return;
      }
      const dx = b.x - a.x, dy = b.y - a.y, k = weight / (Math.sqrt(dx * dx + dy * dy) || 1);
      if (s !== undefined) { leanX[s] += k * dx; leanY[s] += k * dy; }
      if (t !== undefined) { leanX[t] -= k * dx; leanY[t] -= k * dy; }
    },
    step() {
      const warm = groups.filter((g) => g.heat > cold);
      if (!warm.length) return false;
      for (const a of [ax, ay, ox, oy, hits]) a.fill(0);
      for (const g of warm) pushApart(g.from, g.to, x, y, width, ax, ay, ox, oy, hits);
      for (let e = 0; e < springs.length; e += 3) {
        const s = springs[e], t = springs[e + 1], dx = x[t] + vx[t] - x[s] - vx[s], dy = y[t] + vy[t] - y[s] - vy[s], d = Math.sqrt(dx * dx + dy * dy) || 1e-6;
        const rest = 0.5 * (width[s] + width[t]) * Math.max(1, crowd * Math.sqrt(Math.max(friends[s], friends[t])));
        const k = SPRING * springs[e + 2] / Math.min(inner[s], inner[t]) * (1 - rest / d), share = inner[s] / (inner[s] + inner[t]);
        ax[t] -= dx * k * share; ay[t] -= dy * k * share; ax[s] += dx * k * (1 - share); ay[s] += dy * k * (1 - share);
      }
      for (const g of warm) {
        for (let s = g.from; s < g.to; s++) {
          const lean = all[s] ? LEAN * (g.r || width[s]) / all[s] : 0;
          vx[s] = KEEP * (vx[s] + g.heat * (ax[s] + homeX * (g.x - x[s]) + lean * leanX[s]));
          vy[s] = KEEP * (vy[s] + g.heat * (ay[s] + homeY * (g.y - y[s]) + lean * leanY[s]));
          if (s === level.held) { vx[s] = vy[s] = 0; continue; }
          const k = hits[s] ? APART / hits[s] : 0;
          x[s] += vx[s] + k * ox[s]; y[s] += vy[s] + k * oy[s];
          if (!g.parent) continue;
          const dx = x[s] - g.x, dy = y[s] - g.y, d = Math.sqrt(dx * dx + dy * dy), most = g.r - 0.5 * width[s];
          if (d > most) { x[s] = g.x + dx * most / d; y[s] = g.y + dy * most / d; }         // 親の円から出さない(いちばん外側だけは、囲まない)
        }
        g.heat *= COOL;
      }
      return true;
    },
  };
  return level;
}

/** [from, to) のものどうしの反発(Barnes–Hut)。位置の順に並べ、四分木を深さ優先の配列にする。たどるときは、飛ぶ先(skip)を見るだけで済む。 */
function repulsion(max) {
  const LEAF = 12, cap = 2 * max + 64, F = (n) => new Float64Array(n), U = (n) => new Uint32Array(n);
  const keys = F(max), px = F(max), py = F(max), pw = F(max), code = U(max), id = U(max);                      // 並べ替えた点
  const cx = F(cap), cy = F(cap), mass = F(cap), widest = F(cap), reach = F(cap), skip = U(cap), first = U(cap), last = U(cap);   // 四分木の節
  let nodes = 0;
  const spread = (v) => { v = (v | (v << 8)) & 0xff00ff; v = (v | (v << 4)) & 0xf0f0f0f; v = (v | (v << 2)) & 0x33333333; return (v | (v << 1)) & 0x55555555; };

  function build(lo, hi, shift) {
    const k = nodes++;
    let m = 0, sx = 0, sy = 0, w = 0, far = 0;
    for (let p = lo; p < hi; p++) { const a = pw[p] * pw[p]; m += a; sx += a * px[p]; sy += a * py[p]; w = Math.max(w, pw[p]); }
    mass[k] = m; cx[k] = sx /= m; cy[k] = sy /= m; widest[k] = w;
    for (let p = lo; p < hi; p++) far = Math.max(far, (px[p] - sx) * (px[p] - sx) + (py[p] - sy) * (py[p] - sy));
    reach[k] = Math.sqrt(far);                                                    // 重心から、いちばん遠い点まで
    first[k] = lo; last[k] = 0;
    if (hi - lo <= LEAF || shift < 0) last[k] = hi;
    else for (let p = lo, q; p < hi; p = q) {
      const quarter = (code[p] >>> shift) & 3;
      for (q = p + 1; q < hi && ((code[q] >>> shift) & 3) === quarter;) q++;
      build(p, q, shift - 2);
    }
    skip[k] = nodes;
  }

  return (from, to, x, y, width, ax, ay, ox, oy, hits) => {
    const n = to - from;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = from; i < to; i++) { x0 = Math.min(x0, x[i]); x1 = Math.max(x1, x[i]); y0 = Math.min(y0, y[i]); y1 = Math.max(y1, y[i]); }
    const side = Math.max(x1 - x0, y1 - y0, 1e-9), cell = 65535 / side, part = keys.subarray(0, n);
    for (let p = 0; p < n; p++) part[p] = ((spread((x[from + p] - x0) * cell) | (spread((y[from + p] - y0) * cell) << 1)) >>> 0) * 0x100000 + p;
    if (n > LEAF) part.sort();
    for (let p = 0; p < n; p++) { code[p] = Math.floor(part[p] / 0x100000); const i = id[p] = from + part[p] % 0x100000; px[p] = x[i]; py[p] = y[i]; pw[p] = width[i]; }
    nodes = 0;
    build(0, n, 30);
    for (let p = 0; p < n; p++) {
      const X = px[p], Y = py[p], W = pw[p];
      let fx = 0, fy = 0, sx = 0, sy = 0, hit = 0;
      for (let k = 0; k < nodes;) {
        const dx = X - cx[k], dy = Y - cy[k], d2 = dx * dx + dy * dy, clear = Math.max(reach[k] / FAR, reach[k] + 0.5 * (W + widest[k]));
        if (d2 > clear * clear) {
          const f = HOME / Math.PI * mass[k] / d2;
          fx += dx * f; fy += dy * f;
        } else if (last[k]) {
          for (let q = first[k]; q < last[k]; q++) {
            const ex = X - px[q] || (p - q) * 1e-3, ey = Y - py[q], room = 0.5 * (W + pw[q]), e2 = Math.max(ex * ex + ey * ey, 1e-3 * room * room);
            const f = HOME / Math.PI * pw[q] * pw[q] / e2;
            fx += ex * f; fy += ey * f;
            if (e2 < room * room && q !== p) { const o = (room / Math.sqrt(e2) - 1) * pw[q] / (W + pw[q]); sx += ex * o; sy += ey * o; hit++; }  // 小さい方が大きく動く
          }
        } else { k++; continue; }
        k = skip[k];
      }
      const i = id[p];
      ax[i] = fx; ay[i] = fy; ox[i] = sx; oy[i] = sy; hits[i] = hit;
    }
  };
}

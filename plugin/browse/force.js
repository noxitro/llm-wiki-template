// グラフの点を並べる力。DOM に触らないので、ページの中でも Worker でも Node でも動く。
//
// 1 つの点に掛かるのは 5 つ: 真ん中へ戻る力、ほかの点との反発、つながった相手との引き合い、同じ話題のまとまりへ寄る力、重なりを直す動き。
// 反発は、点の数がいくつでも、点 1 つに決まった広さが残る強さにしてある(つながりの無い点も、飛んでいかずに均等に散る)。
// 乱数・時刻・sin・cos・pow は使わない(四則と平方根だけ)。初めの位置は名前だけから決めるので、同じ入力なら、どの PC でも同じ形になる。

const GAP = 15;        // 点どうしの、ふつうの間隔
const HOME = 0.12;     // 真ん中へ戻る強さ。反発も、これに合わせて決まる
const SPRING = 0.28;   // つながったものが引き合う強さ
const APART = 1.5;     // 重なりを 1 回でどれだけ直すか(重なった相手の数で割った平均に掛ける)
const CROWD = 0.45;    // つながりの多い点の周りを、詰まらせないように空ける強さ
const KEEP = 0.6;      // 1 回ごとに残る速さ
const COOL = 0.95;     // 1 回ごとに残る熱
const COLD = 0.006;
const WARM = 0.35;     // つまんで動かしている間の熱
const WIDE = 1.35;     // 横に広く、縦に狭く(画面は、たいてい横長なので)
const FAR = 0.85;      // 離れた集まりを 1 つの点とみなす基準(Barnes–Hut の θ。集まりの半径 ÷ 距離)

/** 力の強さ。どれも 1 がふつう。group は、同じ話題のまとまり(0 で、まとめない)。 */
export const USUAL = { center: 1, repel: 1, link: 1, distance: 1, group: 1 };

/**
 * @param {string[]} names  点ごとの名前。初めの位置を決める
 * @param {string[]} groups  点ごとの、まとまりの名前
 * @param {ArrayLike<number>} edges  [点, 点, 重さ, …]
 * @param {number} pin  真ん中に留める点(無ければ -1)
 */
export function createForce(names, groups, edges, force = USUAL, pin = -1) {
  const count = names.length;
  const kinds = [...new Set(groups)].sort((a, b) => (a < b ? -1 : 1));
  const of = Uint32Array.from(groups, ((at) => (g) => at.get(g))(new Map(kinds.map((g, i) => [g, i]))));
  const model = settle(count, of, kinds.length, force);
  model.tie(edges);
  model.pin = pin;
  // まとまりを 1 つの点とみなして先に並べ、その周りから始める。初めから全部を並べると、まとまりどうしがほどけない
  if (kinds.length > 1) {
    const area = new Float64Array(kinds.length), between = new Map();
    for (let i = 0; i < count; i++) area[of[i]] += model.width[i] * model.width[i];
    for (let e = 0; e < edges.length; e += 3) {
      const a = Math.min(of[edges[e]], of[edges[e + 1]]), b = Math.max(of[edges[e]], of[edges[e + 1]]);
      if (a !== b) between.set(a * kinds.length + b, (between.get(a * kinds.length + b) ?? 0) + edges[e + 2]);
    }
    const heads = [...new Set(kinds.map((g) => g.split("/")[0]))];                                     // 同じ scope の話題は、近くに
    const outer = settle(kinds.length, Uint32Array.from(kinds, (g) => heads.indexOf(g.split("/")[0])), heads.length, { ...USUAL, group: heads.length > 1 ? 2 : 0, repel: 1.1, link: 0.5 });
    const size = Math.sqrt(area.reduce((sum, a) => sum + a, 0));
    kinds.forEach((g, i) => { const [x, y] = spot(g); outer.x[i] = x * size; outer.y[i] = y * size; });
    outer.tie([...between].flatMap(([key, weight]) => [Math.floor(key / kinds.length), key % kinds.length, weight]));
    kinds.forEach((g, i) => { outer.width[i] = 2.3 * Math.sqrt(area[i] / Math.PI) + GAP; });
    while (outer.step());
    for (let i = 0; i < count; i++) {
      const [x, y] = spot(names[i]), r = Math.sqrt(area[of[i]] / Math.PI);
      model.x[i] = outer.x[of[i]] + x * r; model.y[i] = outer.y[of[i]] + y * r;
    }
  } else {
    const size = GAP * Math.sqrt(count);
    for (let i = 0; i < count; i++) { const [x, y] = spot(names[i]); model.x[i] = x * size; model.y[i] = y * size; }
  }
  return {
    /** 1 回分だけ動かす。冷めて止まっていれば false。 */
    step: model.step,
    /** 位置を [x0, y0, x1, y1, …] で書き出す。 */
    write(out = new Float32Array(2 * count)) {
      for (let i = 0; i < count; i++) { out[2 * i] = model.x[i]; out[2 * i + 1] = model.y[i]; }
      return out;
    },
    /** 点 i をつまんで (x, y) に置く。離すときは hold(-1)。 */
    hold(i, x, y) {
      model.held = i;
      if (i < 0) return;
      model.x[i] = x; model.y[i] = y;
      model.heat = Math.max(model.heat, WARM);
    },
    /** 力か線を変えて、いまの形から並べ直す。 */
    change({ force: next, edges: ties }) {
      if (next) model.force = next;
      if (ties) model.tie(ties);
      model.heat = Math.max(model.heat, 0.6);
    },
  };
}

/**
 * 頼まれたことを受けて、位置を返す係。Worker の中でも、Worker が使えないときのページの中でも、同じものを使う。
 * 受け取るもの: { make: [名前, まとまり, 線, 力, 留める点] }・{ hold: [点, x, y] }・{ change: { force, edges } }。
 * 返すもの: { at, still }。作ったときは、落ち着くまで何も返さない(開くたびに点が飛び回るのを見せない)。
 */
export function serve(post) {
  let model = null, running = false, quiet = false;
  const run = () => {
    let going = true;
    for (const end = Date.now() + (quiet ? 40 : 10); going && Date.now() < end;) { going = model.step(); if (!quiet) break; }
    if (!going || !quiet) post({ at: model.write(), still: !going });
    if (!going) quiet = false;
    running = going;
    if (going) setTimeout(run, quiet ? 0 : 12);
  };
  return ({ make, hold, change }) => {
    if (make) { model = createForce(...make); quiet = true; }
    if (hold) model.hold(...hold);
    if (change) model.change(change);
    if (!running) { running = true; run(); }
  };
}

/** 名前から決まる、半径 1 の円の中の 1 点。 */
function spot(name) {
  let h = 2166136261, x, y;
  for (let i = 0; i < name.length; i++) h = Math.imul(h ^ name.charCodeAt(i), 16777619);
  const next = () => (h = (Math.imul(h, 1664525) + 1013904223) | 0) / 2147483648;
  do { x = next(); y = next(); } while (x * x + y * y > 1);
  return [x, y];
}

/** 力学モデル 1 つ。group は点ごとのまとまりの番号、kinds はその数。 */
function settle(count, group, kinds, force) {
  const F = (n = count) => new Float64Array(n), x = F(), y = F(), width = F().fill(GAP), vx = F(), vy = F(), inner = F(), friends = F();
  const ax = F(), ay = F(), ox = F(), oy = F(), hits = F();        // 加わる力と、重なりを直す動き(重なった相手の数で割る)
  const mass = F(kinds), gx = F(kinds), gy = F(kinds);
  const pushApart = repulsion(count), homeX = 2 * HOME / (1 + WIDE * WIDE), homeY = homeX * WIDE * WIDE;
  let springs = [];
  const model = {
    x, y, width, held: -1, pin: -1, heat: 1, force,
    tie(edges) {
      springs = edges;
      inner.fill(0); friends.fill(0);
      for (let e = 0; e < edges.length; e += 3) for (const i of [edges[e], edges[e + 1]]) { inner[i] += edges[e + 2]; friends[i]++; }
      for (let i = 0; i < count; i++) width[i] = GAP * Math.min(1 + 0.12 * Math.sqrt(friends[i]), 2.6);   // つながりの多い点は大きく描くので、広く取る
    },
    step() {
      if (model.heat < COLD) return false;
      const { center, repel, link, distance, group: near } = model.force, { heat } = model;
      for (const a of [ax, ay, ox, oy, hits]) a.fill(0);
      pushApart(count, x, y, width, ax, ay, ox, oy, hits);
      const r = (1 + 1.2 * near) * repel;                          // まとまりへ寄せる分だけ反発も強めると、まとまりの中の間隔は GAP のまま、間だけが空く
      for (let i = 0; i < count; i++) { ax[i] *= r; ay[i] *= r; }
      for (let e = 0; e < springs.length; e += 3) {
        const s = springs[e], t = springs[e + 1], dx = x[t] + vx[t] - x[s] - vx[s], dy = y[t] + vy[t] - y[s] - vy[s], d = Math.sqrt(dx * dx + dy * dy) || 1e-6;
        const rest = 0.6 * distance * (width[s] + width[t]) * Math.max(1, CROWD * Math.sqrt(Math.max(friends[s], friends[t])));
        const k = link * SPRING * springs[e + 2] / Math.min(inner[s], inner[t]) * (1 - rest / d), share = inner[s] / (inner[s] + inner[t]);
        ax[t] -= dx * k * share; ay[t] -= dy * k * share; ax[s] += dx * k * (1 - share); ay[s] += dy * k * (1 - share);
      }
      mass.fill(0); gx.fill(0); gy.fill(0);
      for (let i = 0; i < count; i++) { const m = width[i] * width[i], g = group[i]; mass[g] += m; gx[g] += m * x[i]; gy[g] += m * y[i]; }
      const c = 1.2 * HOME * near;
      for (let i = 0; i < count; i++) {
        const g = group[i];
        vx[i] = KEEP * (vx[i] + heat * (ax[i] - center * homeX * x[i] + c * (gx[g] / mass[g] - x[i])));
        vy[i] = KEEP * (vy[i] + heat * (ay[i] - center * homeY * y[i] + c * (gy[g] / mass[g] - y[i])));
        if (i === model.held) { vx[i] = vy[i] = 0; continue; }
        if (i === model.pin) { x[i] = y[i] = vx[i] = vy[i] = 0; continue; }
        const k = hits[i] ? APART / hits[i] : 0;
        x[i] += vx[i] + k * ox[i]; y[i] += vy[i] + k * oy[i];
      }
      model.heat = model.held >= 0 ? Math.max(WARM, heat * COOL) : heat * COOL;
      return true;
    },
  };
  return model;
}

/** 点どうしの反発(Barnes–Hut)。位置の順に並べ、四分木を深さ優先の配列にする。たどるときは、飛ぶ先(skip)を見るだけで済む。 */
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

  return (n, x, y, width, ax, ay, ox, oy, hits) => {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0; i < n; i++) { x0 = Math.min(x0, x[i]); x1 = Math.max(x1, x[i]); y0 = Math.min(y0, y[i]); y1 = Math.max(y1, y[i]); }
    const side = Math.max(x1 - x0, y1 - y0, 1e-9), cell = 65535 / side, part = keys.subarray(0, n);
    for (let p = 0; p < n; p++) part[p] = ((spread((x[p] - x0) * cell) | (spread((y[p] - y0) * cell) << 1)) >>> 0) * 0x100000 + p;
    if (n > LEAF) part.sort();
    for (let p = 0; p < n; p++) { code[p] = Math.floor(part[p] / 0x100000); const i = id[p] = part[p] % 0x100000; px[p] = x[i]; py[p] = y[i]; pw[p] = width[i]; }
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

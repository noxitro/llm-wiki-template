// グラフの中身: 点(ページ)と線(リンク・似た話題・同じ根拠など)と、並べた位置。
// 初めの形は、名前とつながりと力の強さだけから決まるので、いつ・どの PC で開いても同じ。つまんで動かした分は、覚えない。

import { keep } from './dom.js';
import { serve, USUAL } from './force.js';
import { alive, ask, site, wiki } from './store.js';

// CSP で、スクリプトの URL は決まった作り方のものしか使えない。ここでは、この 1 つだけを通す
const policy = globalThis.trustedTypes?.createPolicy('llm-wiki', { createScriptURL: () => '/app/force-worker.js' });

/** 線の種類。[呼び名, 引き合う強さ, 初めから引くか] */
export const LINES = { link: ['リンク', 1, true], topic: ['同じ語が多い', 0.8, true], evidence: ['同じ根拠', 0.6, true], mention: ['言及', 0.3, false], tag: ['同じタグ', 0.15, false] };
/** まとめ方。[呼び名, 行 → まとまりの名前]。名前の頭が同じもの(scope/話題)は、近くに置かれる。 */
export const GROUPS = {
  '': ['話題', r => r.path.split('/').slice(0, -1).slice(0, 2).join('/')],
  type: ['種類', r => site.kinds[r.type] ?? r.type],
  state: ['状態', r => site.states[r.state]],
  tag: ['タグ', (r, rank) => r.tag.toSorted((a, b) => rank.get(b) - rank.get(a))[0]],
  user: ['書いた人', r => r.user],
  link: ['まとめない', () => ''],
};
const LOOKS = { size: 1, width: 1, text: 1, arrows: false };

/** このブラウザで選んだ、線・力・見せ方。 */
export const chosen = () => {
  const got = keep.get('graph', {});
  const some = (usual, found) => Object.fromEntries(Object.entries(usual).map(([key, value]) => [key, typeof found?.[key] === typeof value ? found[key] : value]));
  return { lines: Array.isArray(got.lines) ? got.lines.filter(k => Object.hasOwn(LINES, k)) : usualLines(), force: some(USUAL, got.force), look: some(LOOKS, got.look) };
};
export const usualLines = () => Object.keys(LINES).filter(k => LINES[k][2]);
export const choose = next => keep.set('graph', { ...keep.get('graph', {}), ...next });
export const forget = () => keep.set('graph', {});

// ---------------------------------------------------------------------------
// 点と線
// ---------------------------------------------------------------------------

let known = { mark: '' };  // wiki が変わったら、全部捨てる

/** 全部の点と、リンク。廃止のページは入れず、そこへのリンクは、まとめた先へつなぐ(使わないことにしたページへのリンクは、入れない)。 */
function base() {
  const mark = `${wiki.key} ${wiki.version}`;
  if (known.mark === mark) return known;
  const rows = alive(wiki.rows);
  const number = new Map(rows.map((r, i) => [r.path, i]));
  const now = row => {
    for (let n = 0; row?.state === 'deprecated' && n < 9; n += 1) row = wiki.by.get(row.next);
    return number.get(row?.path);
  };
  const seen = new Set();
  const link = [];
  for (const [from, to] of wiki.edges) {
    const [a, b] = [now(wiki.rows[from]), now(wiki.rows[to])];
    if (a === undefined || b === undefined || a === b || seen.has(a * rows.length + b)) continue;
    seen.add(a * rows.length + b);
    link.push([a, b, 1]);
  }
  shared?.stop();
  shared = null;
  known = { mark, rows, number, now, lines: new Map([['link', Promise.resolve(link)]]), ties: new Map() };
  return known;
}

/** その種類の線 [[点, 点, 強さ]]。リンクのほかは、サーバーに 1 回だけ聞く。 */
function lines(kind) {
  const at = base();
  if (!at.lines.has(kind)) {
    const run = ask('ties', { kind }).then(({ version, edges }) => {
      if (version !== wiki.version) throw new Error('wiki が新しくなっています');  // 番号がずれているので使えない。画面が新しい版を読んだ後に、聞き直す
      return edges.flatMap(([a, b, weight]) => {
        const [i, j] = [at.now(wiki.rows[a]), at.now(wiki.rows[b])];
        return i === undefined || j === undefined || i === j ? [] : [[i, j, weight]];
      });
    });
    at.lines.set(kind, run);
    run.catch(() => at.lines.delete(kind));
  }
  return at.lines.get(kind);
}

/**
 * 選んだ種類の線をまとめたもの: { kinds, link, ties, near, failed }。link は [元, 先, …]、ties はリンクのほか [点, 点, …](リンクと重なるものは除く)。
 * near は、点ごとの、つながる相手 → 種類の一覧。取り寄せられなかった種類は、failed に入れて、無いまま続ける。
 */
export function tied(kinds) {
  const { ties } = base();
  const key = kinds.join();
  if (!ties.has(key)) {
    const run = gather(kinds);
    ties.set(key, run);
    run.then(({ failed }) => failed.length && ties.delete(key), () => ties.delete(key));
  }
  return ties.get(key);
}

async function gather(kinds) {
  const { rows } = base();
  const failed = [];
  const got = await Promise.all(kinds.map(kind => lines(kind).catch(error => {
    if (error.name === 'AbortError') throw error;
    failed.push(kind);
    return [];
  })));
  const near = rows.map(() => new Map());
  const pairs = new Map();
  const count = {};
  const link = [];
  got.forEach((edges, n) => {
    const kind = kinds[n];
    count[kind] = edges.length;
    for (const [a, b, weight] of edges) {
      for (const [i, j] of [[a, b], [b, a]]) near[i].set(j, [...new Set([...near[i].get(j) ?? [], kind])]);
      if (kind === 'link') link.push(a, b);
      const key = Math.min(a, b) * rows.length + Math.max(a, b);
      pairs.set(key, Math.max(pairs.get(key) ?? 0, LINES[kind][1] * weight));
    }
  });
  const pulls = [...pairs].flatMap(([key, weight]) => [Math.floor(key / rows.length), key % rows.length, weight]);
  const linked = new Set();
  for (let e = 0; e < link.length; e += 2) linked.add(Math.min(link[e], link[e + 1]) * rows.length + Math.max(link[e], link[e + 1]));
  return { kinds, link, ties: [...pairs.keys()].filter(key => !linked.has(key)).flatMap(key => [Math.floor(key / rows.length), key % rows.length]), near, pulls, count, failed };
}

// ---------------------------------------------------------------------------
// 並べる
// ---------------------------------------------------------------------------

/** 点を並べ、動かし続けられるもの。apart なら、別のスレッドで動かす。 */
function engine(names, groups, pulls, force, apart, pin = -1) {
  const heard = new Set();
  let first = null;
  const settled = new Promise(done => { first = done; });
  const made = { at: new Float32Array(2 * names.length), still: false, settled, listen(act, signal) {
    heard.add(act);
    signal?.addEventListener('abort', () => heard.delete(act));
  }, send: () => {}, stop() {} };
  const hear = ({ at, still }) => {
    Object.assign(made, { at, still });
    first?.();
    first = null;
    for (const act of heard) act();
  };
  const make = { make: [names, groups, pulls, force, pin] };
  const here = () => {
    made.send = serve(hear);
    made.send(make);
  };
  if (!apart) here();
  else try {
    const run = new Worker(policy?.createScriptURL('') ?? '/app/force-worker.js', { type: 'module' });
    run.onmessage = ({ data }) => hear(data);
    run.onerror = () => {
      run.terminate();
      here();
    };
    made.send = message => run.postMessage(message);
    made.stop = () => run.terminate();
    made.send(make);
  } catch {
    here();
  }
  return made;
}

let shared = null;  // 全体のグラフ。入口の縮小とグラフの画面で、同じ 1 つを使う

/** 全体のグラフ。落ち着いてから返す。wiki か、まとめ方が変わるまで、並べるのは 1 回だけ。 */
export async function net(by = '') {
  const { rows, number, now, mark } = base();
  const { lines: kinds, force } = chosen();
  const key = JSON.stringify([mark, by, kinds, force]);
  if (shared?.key !== key) {
    const run = { key, stop: () => run.made?.stop() };
    shared?.stop();
    shared = run;
    run.ready = tied(kinds).then(async ties => {
      const rank = new Map();
      for (const tag of rows.flatMap(r => r.tag)) rank.set(tag, (rank.get(tag) ?? 0) + 1);
      const groups = rows.map(r => GROUPS[by][1](r, rank) || (by === 'link' ? '' : 'なし'));
      const made = run.made = engine(rows.map(r => r.path), groups, ties.pulls, force, true);
      await made.settled;
      return { ...ties, rows, number, now, by, groups, made };
    });
    run.ready.catch(() => { if (shared === run) shared = null; });
  }
  return shared.ready;
}

/** 線か力を変えて、いまの形から動かす。返すのは、新しい線の入ったもの。 */
export async function rearrange(found, { lines: kinds, force }) {
  const ties = kinds ? await tied(kinds) : null;
  if (kinds) choose({ lines: kinds });
  if (force) choose({ force });
  const next = { ...found, ...ties };
  if (shared?.made === found.made) Object.assign(shared, { key: JSON.stringify([known.mark, found.by, chosen().lines, chosen().force]), ready: Promise.resolve(next) });
  found.made.send({ change: { force: force ?? undefined, edges: ties?.pulls } });
  return next;
}

/** 1 ページのまわりだけの、小さいグラフ。相手は、近い順に most ページまで。 */
export async function around(path, most = 14) {
  const { rows, number } = base();
  const me = number.get(path);
  if (me === undefined) return null;
  const all = await tied(['link', 'topic', 'evidence', 'mention']);
  const weight = new Map();
  for (let e = 0; e < all.pulls.length; e += 3) {
    const [a, b] = [all.pulls[e], all.pulls[e + 1]];
    if (a === me || b === me) weight.set(a === me ? b : a, all.pulls[e + 2]);
  }
  const some = [me, ...[...weight].sort((a, b) => b[1] - a[1] || a[0] - b[0]).slice(0, most).map(([i]) => i)];
  const slot = new Map(some.map((i, n) => [i, n]));
  const cut = (list, step) => {
    const out = [];
    for (let e = 0; e < list.length; e += step) if (slot.has(list[e]) && slot.has(list[e + 1])) out.push(slot.get(list[e]), slot.get(list[e + 1]), ...list.slice(e + 2, e + step));
    return out;
  };
  const made = engine(some.map(i => rows[i].path), some.map(() => ''), cut(all.pulls, 3), { ...USUAL, distance: 1.6, repel: 2.2, group: 0 }, false, 0);
  await made.settled;
  return { rows: some.map(i => rows[i]), number: new Map(some.map((i, n) => [rows[i].path, n])), by: 'link', groups: some.map(() => ''), made, me: 0, left: weight.size - some.length + 1,
    link: cut(all.link, 2), ties: cut(all.ties, 2), near: some.map(i => new Map([...all.near[i]].filter(([j]) => slot.has(j)).map(([j, kinds]) => [slot.get(j), kinds]))), failed: all.failed };
}

// 本文の木(サーバーの markup.py が作る)を、画面の要素にする。
// 種類ごとに決まった要素だけを作るので、本文に何が書いてあっても、ほかのものは出ない。

import { bare, copy, h, icon, tool } from './dom.js';
import { headingId, pageUrl, to } from './store.js';

const QUOTES = { conflict: ['caution', '矛盾'], note: ['help', '補足'], tip: ['check', 'ヒント'], important: ['here', '大事'], warning: ['caution', '注意'], caution: ['caution', '警告'] };

/** 行内。notes は、脚注の名前 → 見せる題名。無ければ、根拠の番号は、押せないただの数字にする(根拠を出せるのは、ページの画面だけ)。 */
export function inline(nodes, notes = null) {
  return nodes.map(x => {
    if (typeof x === 'string') return x;
    const inside = () => inline(x.c ?? [], notes);
    switch (x.t) {
      case 'b': return h('strong', null, inside());
      case 'i': return h('em', null, inside());
      case 's': return h('s', null, inside());
      case 'code': return h('code', null, x.x);
      case 'br': return h('br');
      case 'note': return !notes ? h('sup', { class: 'cited' }, x.n) : h('button', { type: 'button', class: 'cite', 'aria-haspopup': 'dialog', 'aria-label': `根拠 ${x.n}${notes[x.id] ? `: ${bare(notes[x.id])}` : ''}`, data: { note: x.id } }, x.n);
      case 'a': return h('a', { class: 'outside', link: x.href, title: x.href }, inside(), icon('out', '(外のサイト)'));
      case 'page': return x.to ? h('a', { href: pageUrl(x.to, x.at), data: { path: x.to } }, inside()) : h('a', { href: `#${headingId(x.at)}` }, inside());
      case 'home': return h('a', { href: to() }, inside());
      case 'file': return h('span', { class: 'nowhere', title: `${x.to} は、ページではないので、ここでは開けません` }, inside());
      case 'gone': return h('span', { class: 'nowhere', title: `${x.to} というページはありません` }, inside(), h('span', { class: 'unseen' }, '(無いページ)'));
      case 'img': return x.href ? h('a', { class: 'outside', link: x.href, title: x.href }, icon('file'), x.alt || '画像', icon('out', '(外のサイト)')) : h('span', { class: 'nowhere' }, `画像: ${x.alt || x.to || ''}`);
      default: return '';
    }
  });
}

/** 行内の、見える文字だけ。 */
export const plain = nodes => nodes.map(x => typeof x === 'string' ? x : x.x ?? x.alt ?? plain(x.c ?? [])).join('');

export function blocks(list, notes = null, first = false) {
  return list.map((x, i) => block(x, notes, first && i === 0));
}

function block(x, notes, first) {
  switch (x.t) {
    case 'p': return h('p', { class: first && x.c[0]?.t === 'b' && plain(x.c[0].c) === '要点' ? 'gist' : null }, inline(x.c, notes));
    case 'h': return h(`h${Math.min(x.n, 6)}`, { id: headingId(x.id), tabindex: -1 }, inline(x.c, notes));
    case 'ul': return h('ul', null, x.c.map(item => entry(item, notes)));
    case 'ol': return h('ol', { start: x.n === 1 ? null : x.n }, x.c.map(item => entry(item, notes)));
    case 'quote': {
      const [mark, name] = QUOTES[x.k] ?? [];
      return mark ? h('aside', { class: `told ${x.k}` }, h('p', { class: 'told-name' }, icon(mark), name), blocks(x.c, notes)) : h('blockquote', null, blocks(x.c, notes));
    }
    case 'pre': return code(x.x, x.lang);
    case 'hr': return h('hr');
    case 'table': {
      const side = i => x.align[i] ? `to-${x.align[i]}` : null;
      return h('div', { class: 'wide', tabindex: 0, role: 'region', 'aria-label': '表' }, h('table', null,
        h('thead', null, h('tr', null, x.head.map((c, i) => h('th', { scope: 'col', class: side(i) }, inline(c, notes))))),
        h('tbody', null, x.rows.map(row => h('tr', null, x.head.map((_, i) => h('td', { class: side(i) }, inline(row[i] ?? [], notes))))))));
    }
    default: return null;
  }
}

/** 箇条書きの 1 つ。段落 1 つだけなら、段落の枠を外して詰める。 */
function entry(item, notes) {
  const [head, ...rest] = item.c;
  const task = 'done' in item ? h('span', { class: item.done ? 'task done' : 'task', role: 'img', 'aria-label': item.done ? '済み' : 'まだ' }, item.done ? icon('check') : null) : null;
  return h('li', { class: task ? 'has-task' : null }, task, head?.t === 'p' ? inline(head.c, notes) : head ? block(head, notes) : null, blocks(rest, notes));
}

// ---------------------------------------------------------------------------
// コード
// ---------------------------------------------------------------------------

const NAMES = { sh: 'シェル', bash: 'シェル', shell: 'シェル', console: 'シェル', powershell: 'PowerShell', ps1: 'PowerShell', bat: 'バッチ', cmd: 'バッチ', text: '', txt: '', cpp: 'C++', c: 'C', cs: 'C#', py: 'Python', python: 'Python', js: 'JavaScript', ts: 'TypeScript', cmake: 'CMake', json: 'JSON', yaml: 'YAML', yml: 'YAML', toml: 'TOML', glsl: 'GLSL', hlsl: 'HLSL', kotlin: 'Kotlin', kt: 'Kotlin', groovy: 'Groovy', sql: 'SQL', diff: '差分' };

export function code(text, lang = '') {
  const name = NAMES[lang] ?? lang;
  return h('figure', { class: 'code' },
    h('figcaption', null, h('span', null, name), tool('copy', 'コードをコピー', () => copy(text, 'コードをコピーしました'))),
    h('pre', { tabindex: 0 }, h('code', null, painted(text, lang))));
}

const HASH = new Set(['py', 'python', 'sh', 'bash', 'shell', 'console', 'yaml', 'yml', 'toml', 'cmake', 'powershell', 'ps1', 'ruby', 'rb', 'make', 'makefile', 'dockerfile', 'r', 'perl', 'properties', 'gitignore', 'ini', 'conf']);
const DASH = new Set(['sql', 'lua', 'haskell', 'hs', 'ada']);
const PLAIN = new Set(['', 'text', 'txt', 'log', 'output', 'md', 'markdown', 'mermaid', 'csv']);
const STRINGS = '"(?:[^"\\\\\\n]|\\\\.)*"|\'(?:[^\'\\\\\\n]|\\\\.)*\'|`[^`]*`';
const REST = '\\b\\d[\\w.]*\\b|[A-Za-z_$][\\w$]*';
const GRAMMARS = {
  slash: new RegExp(`(//.*|/\\*[\\s\\S]*?\\*/)|(${STRINGS})|(${REST}|#[a-z]+)`, 'g'),
  hash: new RegExp(`((?<![\\w$\\\\])#.*)|(${STRINGS})|(${REST})`, 'g'),
  dash: new RegExp(`(--.*|/\\*[\\s\\S]*?\\*/)|(${STRINGS})|(${REST})`, 'g'),
};
const KEYWORDS = new Set(`if else elif elseif endif for foreach endforeach while endwhile do done then fi case esac switch default break continue return function endfunction macro endmacro def class struct enum union interface trait impl
import from export include require package namespace using module use const constexpr let var val static public private protected internal void int uint float double bool char long short unsigned signed auto string
true false null nullptr undefined none nil True False None TRUE FALSE NULL ON OFF new delete try catch finally except raise throw throws async await yield in of is not and or with as lambda template typename override virtual inline extern
this self super func fn fun defer go range type pub mut match where when typedef volatile operator goto sizeof select insert update into values set create table index drop alter join left inner outer on group by order limit begin commit rollback pragma
SELECT INSERT UPDATE DELETE FROM WHERE INTO VALUES SET CREATE TABLE INDEX DROP ALTER JOIN LEFT INNER OUTER GROUP BY ORDER LIMIT BEGIN COMMIT ROLLBACK PRAGMA PRIMARY KEY NOT AND OR AS IN IS EXISTS UNIQUE
vec2 vec3 vec4 mat3 mat4 float2 float3 float4 float4x4 uniform varying layout precision highp mediump lowp #include #define #if #ifdef #ifndef #else #endif #pragma #error #version`.split(/\s+/));

/** コードに、うすく色を付ける。どの言葉でも通じる 4 つ(注・文字列・数・決まった語)だけを見分ける。 */
function painted(text, lang = '') {
  if (lang === 'diff') return text.split('\n').flatMap((line, i, all) => [h('span', { class: line[0] === '+' ? 'ins' : line[0] === '-' ? 'del' : line[0] === '@' ? 'c' : null }, line), i < all.length - 1 ? '\n' : '']);
  if (PLAIN.has(lang) || text.length > 10_000) return [text];
  const out = [];
  let at = 0;
  for (const m of text.matchAll(GRAMMARS[HASH.has(lang) ? 'hash' : DASH.has(lang) ? 'dash' : 'slash'])) {
    const kind = m[1] ? 'c' : m[2] ? 's' : KEYWORDS.has(m[3]) ? 'k' : /^\d/.test(m[3]) ? 'n' : '';
    if (!kind) continue;
    out.push(text.slice(at, m.index), h('span', { class: kind }, m[0]));
    at = m.index + m[0].length;
  }
  return [...out, text.slice(at)];
}

/** 動かしたコマンドと、その出力の記録。`>` や `$` で始まる行(人が打った行)を、目立たせる。 */
export function recorded(text, most = Infinity) {
  const lines = text.split('\n');
  const shown = lines.slice(0, most);
  return h('pre', { class: 'record', tabindex: 0 }, h('code', null, shown.flatMap((line, i) => {
    const m = /^(\s*(?:PS [^>\n]*>|[A-Za-z]:\\[^>\n]*>|[>$#])\s)(.+)$/.exec(line);
    return [m ? h('span', { class: 'typed' }, m[1], h('b', null, m[2])) : line, i < shown.length - 1 ? '\n' : ''];
  }), lines.length > most ? h('span', { class: 'cut' }, `\n… ほか ${lines.length - most} 行`) : null));
}


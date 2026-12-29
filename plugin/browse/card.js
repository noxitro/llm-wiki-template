// 小窓: リンクの行き先の下見と、根拠の中身。1 つの枠を使い回す。
// マウスを置くか、リンクを選んで Alt+↑ で出る。根拠の番号は、押しても出る。

import { fill, h, titled, typing, when } from './dom.js';
import { light } from './lit.js';
import { blocks } from './markup.js';
import { away, failed, place, state, troubles, typeName, waiting } from './parts.js';
import { chosen } from './prefs.js';
import { evidenceBody, evidenceFacts } from './proof.js';
import { detail, evidence, pageUrl } from './store.js';

const OPEN = 350;
const CLOSE = 200;

const box = h('div', { class: 'card', popover: 'manual', role: 'dialog', tabindex: -1 });
let from = null;   // どの要素から出したか
let timer = 0;

/** 枠を、押した所のすぐ下(入らなければ上)に出す。 */
function put(anchor) {
  const at = anchor.getClientRects()[0] ?? anchor.getBoundingClientRect();
  box.style.maxBlockSize = 'none';
  const { offsetWidth: w, offsetHeight: tall } = box;
  const below = at.bottom + 6 + tall <= innerHeight - 8 || at.top < innerHeight / 2;
  box.style.insetInlineStart = `${Math.max(8, Math.min(at.left, innerWidth - w - 8))}px`;
  box.style.insetBlockStart = `${below ? at.bottom + 6 : Math.max(8, at.top - 6 - tall)}px`;
  box.style.maxBlockSize = `${Math.max(120, below ? innerHeight - at.bottom - 14 : at.top - 14)}px`;
}

const isOpen = () => box.matches(':popover-open');

/** get は、中身と、置いた後にすることを返す。 */
async function open(anchor, label, get, focus) {
  clearTimeout(timer);
  if (!box.isConnected) document.body.append(box);
  from = anchor;
  box.setAttribute('aria-label', label);
  fill(box, waiting(3));
  if (!isOpen()) box.showPopover();
  put(anchor);
  if (focus) box.focus();
  let after = null;
  try {
    const [inside, then] = await get();
    if (from !== anchor || !isOpen()) return;
    fill(box, inside);
    after = then;
  } catch (error) {
    if (from === anchor) fill(box, failed(error));
  }
  if (from === anchor) put(anchor);
  after?.();
}

export function close(back = false) {
  clearTimeout(timer);
  const anchor = from;
  from = null;
  CSS.highlights?.delete('peek');
  const inside = box.contains(document.activeElement);
  if (isOpen()) box.hidePopover();
  if (back || inside) anchor?.focus();
}

// ---------------------------------------------------------------------------
// 中身
// ---------------------------------------------------------------------------

/** 行き先の本文を、その見出しか、探した語の所から。 */
async function pageCard(link) {
  const { path } = link.dataset;
  const url = new URL(link.href, location);
  const page = await detail(path);
  const body = h('div', { class: 'card-body prose tight', tabindex: 0 }, page.fetched ? blocks(page.blocks) : away());
  for (const el of body.querySelectorAll('[id]')) {  // 下の画面の見出しと、同じ id にしない
    el.dataset.at = el.id;
    el.removeAttribute('id');
  }
  return [[h('p', { class: 'card-title' }, h('a', { href: link.getAttribute('href') }, titled(page.title))),
    h('p', { class: 'facts' }, place(page, false), state(page.state), page.type ? h('span', null, typeName(page.type)) : null, troubles(page), when(page.updated)), body], () => {
    const head = url.hash && body.querySelector(`[data-at="${CSS.escape(decodeURIComponent(url.hash.slice(1)))}"]`);
    const hit = light(body, url.searchParams.getAll('find').filter(Boolean), 'peek')[0]?.startContainer.parentElement;
    const at = head || hit;
    if (at) body.scrollTop = at.getBoundingClientRect().top - body.getBoundingClientRect().top - (head ? 0 : 60);
  }];
}

async function evidenceCard(path, title) {
  const [found] = await evidence([path]);
  return [[h('p', { class: 'card-title' }, h('a', { href: pageUrl(path) }, titled(found.title || title || path))), evidenceFacts(found), found.from ? h('p', { class: 'soft' }, found.from) : null, h('div', { class: 'card-body', tabindex: 0 }, evidenceBody(found, 200))]];
}

/** 押したら、すぐ出す(もう一度押すと閉じる)。触れただけ(touched)なら、少し待ってから。 */
function show(anchor, label, get, touched) {
  if (touched) return anchor === from ? clearTimeout(timer) : soon(() => anchor.isConnected && open(anchor, label, get, false));
  if (from === anchor && isOpen() && box.contains(document.activeElement)) return close(true);
  return open(anchor, label, get, true);
}
const soon = act => {
  clearTimeout(timer);
  timer = setTimeout(act, OPEN);
};

/** 本文の番号から、根拠を。 */
export const showEvidence = (anchor, path, title, touched) => show(anchor, '根拠', () => evidenceCard(path, title), touched);
/** 根拠の一覧に無い、本文に書いてある注。 */
export const showNote = (anchor, nodes, touched) => show(anchor, '注', async () => [h('div', { class: 'prose tight' }, h('p', null, nodes))], touched);

const preview = (link, focus) => open(link, '行き先の下見', () => link.dataset.path.startsWith('raw/') ? evidenceCard(link.dataset.path) : pageCard(link), focus);

// ---------------------------------------------------------------------------
// 出し入れ
// ---------------------------------------------------------------------------

const LINK = 'a[data-path]';
const linked = event => event.target instanceof Element ? event.target.closest(LINK) : null;
const leaving = () => {
  clearTimeout(timer);
  if (from && !box.contains(document.activeElement)) timer = setTimeout(close, CLOSE);
};

export function watch() {
  document.addEventListener('pointerover', event => {
    const link = linked(event);
    const how = chosen('hover');
    if (event.pointerType !== 'mouse' || !link || box.contains(link) || how === 'off' || how === 'ctrl' && !event.ctrlKey && !event.metaKey) return;
    if (!link.dataset.path.startsWith('raw/')) detail(link.dataset.path).catch(() => {});  // 出すときと、開いたときに待たせないように、先に読む
    if (link === from) clearTimeout(timer);
    else soon(() => link.isConnected && preview(link, false));
  });
  document.addEventListener('pointerout', event => {
    if (linked(event) || event.target.closest?.('.cite')) leaving();
  });
  box.addEventListener('pointerenter', () => clearTimeout(timer));
  box.addEventListener('pointerleave', leaving);
  document.addEventListener('pointerdown', event => from && !box.contains(event.target) && !from.contains(event.target) && close());
  box.addEventListener('focusout', event => event.relatedTarget && !box.contains(event.relatedTarget) && close());
  document.addEventListener('keydown', event => {
    if (typing(event)) return;
    if (event.key === 'Escape' && from) {
      event.preventDefault();
      close();
    } else if (event.key === 'ArrowUp' && event.altKey && !event.ctrlKey && !event.metaKey) {
      const link = document.activeElement?.closest?.(LINK);
      if (!link) return;
      event.preventDefault();
      preview(link, true);
    }
  });
  addEventListener('scroll', () => from && !box.contains(document.activeElement) && close(), { passive: true });
}

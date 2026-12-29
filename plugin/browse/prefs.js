// この端末での見え方(明るさ・字の大きさ・行の長さ・下見・近道)と、キーの一覧。

import { h, icon, keep, tool } from './dom.js';

const MAC = /Mac|iPhone|iPad/.test(navigator.userAgentData?.platform ?? navigator.platform);
export const CTRL = MAC ? '⌘' : 'Ctrl';

const CHOICES = {
  theme: ['明るさ', { '': 'OS に合わせる', light: '明るい', dark: '暗い' }],
  size: ['字の大きさ', { small: '小さい', '': 'ふつう', large: '大きい' }],
  measure: ['本文の行の長さ', { '': '読みやすい長さ', wide: '長い' }],
  hover: ['リンクにマウスを置いたときの下見', { '': '出す', ctrl: `${CTRL} を押している間だけ`, off: '出さない' }],
  fresh: ['開いている間に wiki が変わったとき', { '': '木と件数に反映する', off: '知らせるだけ' }],
};
const SWITCHES = [
  ['keys', true, '1 文字の近道(/ と ?)を使う'],
  ['obsidian', false, `Obsidian と同じ近道を足す(${CTRL}+P で操作、${CTRL}+G でグラフ)`],
];
const KEYS = [
  [`${CTRL} + K`, 'ページを探して開く'],
  [`${CTRL} + O`, '同じ'],
  ['/', '同じ(文字を打つ所の外で)'],
  [`${CTRL} + Shift + F`, '検索の画面を開く'],
  ['↓ ↑', '検索や一覧で、欄から 1 件目へ、前後の件へ'],
  ['Alt + ↑', '選んでいるリンクの行き先を下見する'],
  ['Alt + ←', '前に見ていた所へ戻る(ブラウザの「戻る」と同じ)'],
  ['Esc', '下見や小窓を閉じる'],
  ['↑ ↓ ← →', 'グラフを選んでいるとき、動かす'],
  ['+ -', 'グラフの拡大と縮小(0 で全体)'],
  ['?', 'この一覧'],
];

export const chosen = name => keep.get(name, '');
export function choose(name, value) {
  keep.set(name, value);
  if (value) document.documentElement.dataset[name] = value;
  else delete document.documentElement.dataset[name];
  dispatchEvent(new CustomEvent('look', { detail: name }));
}

export const singleKeys = () => keep.get('keys', true);

const radios = ([name, [label, options]]) => h('fieldset', null, h('legend', null, label), h('div', { class: 'choices' }, Object.entries(options).map(([value, text]) => h('label', null,
  h('input', { type: 'radio', name, checked: chosen(name) === value, on: { change: () => choose(name, value) } }), text))));

/** 画面の真ん中の小窓。閉じるのは、ボタン・Esc・外を押す、のどれでも。 */
export function dialog(name, ...inside) {
  const box = h('dialog', { class: 'sheet', 'aria-label': name, closedby: 'any' },
    h('header', null, h('h2', null, name), tool('close', '閉じる', () => box.close())), inside, h('div', { class: 'said unseen', role: 'status' }));
  box.addEventListener('close', () => box.remove());
  if (!('closedBy' in HTMLDialogElement.prototype)) box.addEventListener('click', event => event.target === box && box.close());
  document.body.append(box);
  box.showModal();
  return box;
}

export function openPrefs() {
  dialog('表示とキー',
    Object.entries(CHOICES).map(radios),
    h('h3', null, 'キー'),
    h('dl', { class: 'keys' }, KEYS.map(([key, what]) => [h('dt', null, key.split(' + ').flatMap((k, i) => [i ? ' + ' : null, k.split(' ').map(one => h('kbd', null, one))])), h('dd', null, what)])),
    SWITCHES.map(([name, usual, text]) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: keep.get(name, usual), on: { change: event => keep.set(name, event.target.checked) } }), text)),
    h('p', null, h('a', { href: '/app/settings.html' }, 'AI の書き方・使う wiki・プロジェクトを決める(設定の画面)')),
    h('p', { class: 'soft' }, icon('help'), 'ここで選んだことと、しおりは、このブラウザだけに残ります。wiki には何も書きません。'));
}

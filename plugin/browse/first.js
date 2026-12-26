// 画面を描く前に、選んだ見た目(明るさ・字の大きさ・行の長さ)を当てる。後から当てると、開くたびに一瞬ちがう色が見える。
for (const name of ['theme', 'size', 'measure']) {
  try {
    const value = JSON.parse(localStorage.getItem(`llm-wiki:${name}`));
    if (typeof value === 'string') document.documentElement.dataset[name] = value;
  } catch { /* 覚えが読めなければ、ふつうの見た目で開く */ }
}

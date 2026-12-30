// Copilot に、設定の画面を出す canvas と、それを開くコマンド(/wiki-settings)を足す。画面そのものは、ブラウザで開くものと同じ(plugin/browse/settings.html)。
import { execFile } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

// 名前の変わる前の Copilot では、古い名前と、古い渡し方だけが使える
const sdk = await import('@microsoft/copilot-sdk/extension').then(
  it => ({ ...it, offer: (definitions, commands) => ({ canvases: { definitions }, interaction: { commands } }) }),
  () => import('@github/copilot-sdk/extension').then(it => ({ ...it, offer: (canvases, commands) => ({ canvases, commands }) })));
// 起動する前の Copilot は、この宣言だけを読んで、コマンドと canvas を一覧に出す
const { canvases: [canvas], commands: [command] } = JSON.parse(readFileSync(new URL('./extension.json', import.meta.url), 'utf8'));
const script = fileURLToPath(new URL('../../../scripts/wiki.py', import.meta.url));

const run = (command, args) => new Promise((done, fail) => execFile(command, args, { encoding: 'utf8', timeout: 40_000, windowsHide: true, env: { ...process.env, PYTHONUTF8: '1' } }, (error, out) =>
  error && !out ? fail(error) : done(out.trim())));

/** `wiki.py settings` の返事。right は、うまくいったときの返事の形。folder は、いまの作業フォルダ。 */
async function settings(right, folder, ...options) {
  let last;
  for (const python of ['python', 'python3']) {
    try {
      const out = await run(python, [script, 'settings', ...options, ...(folder ? ['--folder', folder] : [])]);
      if (right.test(out)) return out;
      throw new Error(out.replace(/^state: \S+\s*/, '') || '返事が無い');
    } catch (error) {
      last = last && error.code === 'ENOENT' ? last : error;
    }
  }
  throw new sdk.CanvasError('settings_unavailable', last.code === 'ENOENT' ? 'Python 3.10 以上が見つかりません' : last.message);
}

/** canvas に出す URL(開けるのは 1 回だけ)を、閲覧のサーバーから受け取る(動いていなければ起動する)。 */
const open = async ctx => ({ title: canvas.displayName, url: await settings(/^http:\/\/127\.0\.0\.1:\d+\/app\/settings\.html#ticket=\S+$/, ctx?.workingDirectory ?? ctx?.session?.workingDirectory, '--panel') });

/** コマンドを打ったとき。打つたびに canvas を増やさないように、いつも同じ番号で開く。canvas を出せない所では、いつものブラウザで開く。 */
async function show() {
  const session = await joining;
  const shown = session.capabilities?.ui?.canvases && await session.rpc.canvas.open({ canvasId: canvas.id, instanceId: canvas.id, input: {} }).catch(() => null);
  if (shown) return;
  const here = await session.rpc.metadata.snapshot().catch(() => null);
  await session.log(await settings(/^(?!state: )./, here?.workingDirectory), { ephemeral: true });
}

const joining = sdk.joinSession(sdk.offer([sdk.createCanvas({ ...canvas, open })], [{ ...command, handler: show }]));
await joining;

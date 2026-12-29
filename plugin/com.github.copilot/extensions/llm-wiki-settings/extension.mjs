// Copilot の canvas に、設定の画面を出す。画面そのものは、ブラウザで開くものと同じ(plugin/browse/settings.html)。
import { execFile } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

// 名前の変わる前の Copilot では、古い名前と、古い渡し方だけが使える
const sdk = await import('@microsoft/copilot-sdk/extension').then(it => ({ ...it, wrap: definitions => ({ definitions }) }), () => import('@github/copilot-sdk/extension').then(it => ({ ...it, wrap: list => list })));
const [canvas] = JSON.parse(readFileSync(new URL('./extension.json', import.meta.url), 'utf8')).canvases;
const script = fileURLToPath(new URL('../../../scripts/wiki.py', import.meta.url));

const run = (command, args) => new Promise((done, fail) => execFile(command, args, { encoding: 'utf8', timeout: 40_000, windowsHide: true, env: { ...process.env, PYTHONUTF8: '1' } }, (error, out) =>
  error && !out ? fail(error) : done(out.trim())));

/** 1 回だけ開ける URL を、閲覧のサーバーから受け取る(動いていなければ起動する)。folder は、いまの作業フォルダ。 */
async function url(folder) {
  let last;
  for (const command of ['python', 'python3']) {
    try {
      const out = await run(command, [script, 'settings', '--panel', ...(folder ? ['--folder', folder] : [])]);
      if (/^http:\/\/127\.0\.0\.1:\d+\/app\/settings\.html#ticket=\S+$/.test(out)) return out;
      throw new Error(out || '返事が無い');
    } catch (error) {
      last = last && error.code === 'ENOENT' ? last : error;
    }
  }
  throw new sdk.CanvasError('settings_unavailable', last.code === 'ENOENT' ? 'Python 3.10 以上が見つかりません' : last.message);
}

await sdk.joinSession({ canvases: sdk.wrap([sdk.createCanvas({ ...canvas, open: async ctx => ({ title: canvas.displayName, url: await url(ctx?.workingDirectory ?? ctx?.session?.workingDirectory) }) })]) });

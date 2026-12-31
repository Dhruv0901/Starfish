// node render.mjs stills 1.5 6.9 ...   |   node render.mjs video <ffmpeg.exe> <first> <end> <out.mp4>
import { spawn } from 'child_process';
import { mkdtempSync, writeFileSync, mkdirSync, rmSync } from 'fs';
import { once } from 'events';
import { tmpdir } from 'os';
import { join } from 'path';
const V = !!process.env.VERTICAL, [W, H] = V ? [1080, 1920] : [1920, 1080], DIR = V ? 'stills-v/' : 'stills/';
const [mode, ...args] = process.argv.slice(2), FPS = 30;
const profile = mkdtempSync(join(tmpdir(), 'brag-'));
const chrome = spawn('C:/Program Files/Google/Chrome/Application/chrome.exe', ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`, '--allow-file-access-from-files', '--hide-scrollbars', '--force-device-scale-factor=1', `--window-size=${W},${H}`, '--no-first-run', '--disable-extensions', 'about:blank']);
const port = await new Promise((ok, no) => { let s = ''; chrome.stderr.on('data', (d) => { s += d; const m = s.match(/127\.0\.0\.1:(\d+)/); if (m) ok(m[1]); }); chrome.on('exit', () => no(new Error('chrome exited: ' + s))); });
const page = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl); await once(ws, 'open');
let id = 0; const wait = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); if (wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); } };
const send = async (method, params = {}) => { const m = await new Promise((r) => { wait.set(++id, r); ws.send(JSON.stringify({ id, method, params })); }); if (m.error || m.result?.exceptionDetails) throw new Error(JSON.stringify(m)); return m.result; };
const run = (expression) => send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
await send('Page.navigate', { url: new URL('index.html', import.meta.url).href + (V ? '#v' : '') });
for (let i = 0; i < 100 && (await run('typeof window.seek')).result.value !== 'function'; i++) await new Promise((r) => setTimeout(r, 100));
console.log('fonts', (await run('window.ready')).result.value);
const shot = async (t) => { await run(`seek(${t})`); return Buffer.from((await send('Page.captureScreenshot', { format: 'png', optimizeForSpeed: true })).data, 'base64'); };
if (mode === 'stills') {
  mkdirSync(new URL(DIR, import.meta.url), { recursive: true });
  for (const t of args) writeFileSync(new URL(`${DIR}${t}.png`, import.meta.url), await shot(+t));
} else {
  const ff = spawn(args[0], ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-c:v', 'png', '-r', FPS, '-i', '-', '-c:v', 'libx264', '-crf', '14', '-preset', 'medium', '-pix_fmt', 'yuv420p', '-vf', 'scale=out_color_matrix=bt709:out_range=tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', args[3]].map(String), { stdio: ['pipe', 'inherit', 'inherit'] });
  for (let f = +args[1]; f < +args[2]; f++) { if (!ff.stdin.write(await shot(f / FPS))) await once(ff.stdin, 'drain'); if (f % 120 === 0) console.log('frame', f); }
  ff.stdin.end(); const [code] = await once(ff, 'exit'); console.log('ffmpeg exit', code);
}
await send('Browser.close').catch(() => {}); ws.close();
setTimeout(() => { try { rmSync(profile, { recursive: true, force: true }); } catch {} process.exit(0); }, 1500);

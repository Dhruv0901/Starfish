// Runs the app's real createSearch() under Node with Node's own HTTP client, one search per line of standard input.
// Used by tests/test_e2e.py and Scripts/e2e_bench.py. It needs no npm packages. It has no screen, so it never reports
// `usable`: its last stage is `mapped`.
//   node mobile/scripts/adapter-driver.mjs http://127.0.0.1:PORT
// In:  {"query", "code"?, "share"?: boolean, "timeoutMs"?, "cancel"?: "before" | "reading_code" | "after_dispatch"}
// Out: {"result", "events": [one timing record per stage]}
import { registerHooks } from 'node:module';
import { createInterface } from 'node:readline';

// Two things Node lacks: the phone's storage, and the bundler's lookup of './x' as './x.ts'.
const STORAGE = `const m = new Map();
export default { getItem: async (k) => m.get(k) ?? null, setItem: async (k, v) => void m.set(k, v) };`;
registerHooks({
  resolve(name, context, next) {
    if (name === '@react-native-async-storage/async-storage') {
      return { url: `data:text/javascript,${encodeURIComponent(STORAGE)}`, shortCircuit: true };
    }
    return next(/^\.\/\w+$/.test(name) ? `${name}.ts` : name, context);
  },
});
const { createSearch, saveTesterCode } = await import('../src/search.ts');
const { saveSharing } = await import('../src/sharing.ts');
const { createTiming } = await import('../src/timing.ts');

const [origin] = process.argv.slice(2);
const events = new Map(); // attempt -> its records
const timing = createTiming({
  build: 'node-adapter',
  write: (line) => {
    const event = JSON.parse(line.slice('STARFISH_TIMING '.length));
    events.set(event.attempt, [...(events.get(event.attempt) ?? []), event]);
  },
});
let attempts = 0;

async function run({ query, code = 'tester-code', share = false, timeoutMs, cancel }) {
  await saveTesterCode(code);
  await saveSharing(share);
  const search = createSearch({ mode: 'live', apiBaseUrl: origin, allowHttp: true, timeoutMs });
  const controller = new AbortController();
  if (cancel === 'before') controller.abort();
  const attempt = ++attempts;
  const mark = timing.start();
  const pending = search(query, controller.signal, (stage, facts) => {
    mark(stage, facts);
    // Long enough for the request to reach the server, and shorter than the scripted delay that tests use.
    if (stage === 'dispatch' && cancel === 'after_dispatch') setTimeout(() => { mark('cancelled'); controller.abort(); }, 150);
  });
  if (cancel === 'reading_code') controller.abort();
  const result = await pending;
  process.stdout.write(`${JSON.stringify({ result, events: events.get(attempt) })}\n`);
  events.delete(attempt);
}

for await (const line of createInterface({ input: process.stdin })) {
  const command = JSON.parse(line);
  // A list is sent all at once, as from several phones. Answers then come back in the order they finish.
  if (Array.isArray(command)) await Promise.all(command.map(run));
  else await run(command);
}

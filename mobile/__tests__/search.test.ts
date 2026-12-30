import AsyncStorage from '@react-native-async-storage/async-storage';

import { CATALOGUE_EXAMPLE, ERROR_EXAMPLE, errorAnswer, LIVE_EXAMPLE, liveAnswer, MOCK_EXAMPLE } from '../__fixtures__/live';
import { demoSearch } from '../src/catalog';
import { createSearch, saveTesterCode, TESTER_CODE_KEY } from '../src/search';

const names = (q: string) => demoSearch(q).map((p) => p.name);

describe('demo search', () => {
  test.each(['Milk for my coffee', 'Gluten-free pasta', 'Snacks for school lunchboxes', 'Something to clean the dishes'])(
    'example "%s" has results',
    (q) => expect(names(q).length).toBeGreaterThan(0),
  );

  test('milk for coffee includes Barista oat milk at 1 L', () => {
    expect(demoSearch('Milk for my coffee').find((p) => p.name === 'Barista oat milk')?.detail).toBe('1 L');
  });

  test('gluten-free penne ranks first and ahead of ordinary pasta', () => {
    const r = names('Gluten-free pasta');
    expect(r[0]).toBe('Gluten-free penne');
    expect(r.indexOf('Gluten-free penne')).toBeLessThan(r.indexOf('Spaghetti'));
  });

  test('ordinary typed queries, plurals and case', () => {
    expect(names('bananas')[0]).toBe('Bananas');
    expect(names('EGGS')[0]).toBe('Free-range eggs');
    expect(names('dishwasher')).toContain('Dishwasher tablets');
  });

  test('deterministic, at most six, nothing for stop words or gibberish', () => {
    expect(names('milk')).toEqual(names('milk'));
    expect(names('milk dairy cheese butter eggs bread').length).toBe(6);
    expect(names('something for me')).toEqual([]);
    expect(names('zzqx flurb')).toEqual([]);
  });
});

function fakeFetch(respond: () => Promise<Response> | Response) {
  return jest.fn((_url: string, _init?: RequestInit) => Promise.resolve(respond())) as unknown as jest.Mock & typeof fetch;
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const live = (fetchImpl: typeof fetch, extra = {}) => createSearch({ mode: 'live', apiBaseUrl: 'https://api.example.test/', fetchImpl, ...extra });

describe('live search', () => {
  beforeEach(async () => {
    await AsyncStorage.clear();
    await saveTesterCode('  tester-123 ');
  });

  test('sends the agreed request and keeps backend order and wording', async () => {
    const f = fakeFetch(() => json(LIVE_EXAMPLE));
    const result = await live(f)('Milk for my coffee');

    const [url, init] = f.mock.calls[0];
    expect(url).toBe('https://api.example.test/recommendations');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({ prompt: 'Milk for my coffee', top_n: 6 });
    expect((init.headers as Record<string, string>)['X-Starfish-Tester-Code']).toBe('tester-123');
    expect(result).toEqual({
      ok: true,
      products: LIVE_EXAMPLE.data.products.map((p: any) => ({ name: p.name, meta: p.description, detail: p.description, category: undefined })),
      meta: { requestId: LIVE_EXAMPLE.request_id, source: 'model_suggestion' },
    });
  });

  test('the backend’s pack and cautions are kept; the local catalogue only lends its category', async () => {
    const detail = 'Full cream dairy milk, 1 L bottle. Check the label: dietary suitability isn\'t confirmed.';
    const result = await live(fakeFetch(() => json(liveAnswer([{ name: 'Full cream milk', description: detail }]))))('milk');
    expect(result).toMatchObject({ ok: true, products: [{ name: 'Full cream milk', meta: detail, detail, category: 'Dairy & eggs' }] });
    // The demo still uses its own pack for the same name.
    const demo = await createSearch({ mode: 'demo', demoDelayMs: 0 })('full cream milk');
    expect(demo.ok && demo.products[0]).toMatchObject({ name: 'Full cream milk', detail: '2 L' });
  });

  test('a catalogue answer reads like any live answer, and a mock one is still refused', async () => {
    const detail = 'Double Coat chocolate biscuits, 200 g pack.';
    expect(await live(fakeFetch(() => json(CATALOGUE_EXAMPLE)))('Tim Tam Double Coat 200g')).toEqual({
      ok: true, products: [{ name: "Arnott's Tim Tam Double Coat", meta: detail, detail, category: undefined }],
      meta: { requestId: CATALOGUE_EXAMPLE.request_id, source: 'catalogue' },
    });
    const mock = { ...CATALOGUE_EXAMPLE, data: { ...CATALOGUE_EXAMPLE.data, provider_mode: 'mock' } };
    expect(await live(fakeFetch(() => json(mock)))('x')).toMatchObject({ ok: false, retryable: false });
  });

  test('a successful empty response is ok with no products', async () => {
    expect(await live(fakeFetch(() => json(liveAnswer([]))))('x')).toMatchObject({ ok: true, products: [] });
  });

  // Each row breaks one rule of a valid answer. The unbroken answers are the controls.
  const six = liveAnswer([1, 2, 3, 4, 5, 6].map((n) => ({ name: `Item ${n}`, description: 'A grocery product.' })));
  const data = (change: object, from: any = LIVE_EXAMPLE) => ({ ...from, data: { ...from.data, ...change } });
  const row = (change: object) => data({ products: LIVE_EXAMPLE.data.products.map((p: any, i: number) => (i === 1 ? { ...p, ...change } : p)) });

  test('controls: the answers the next test breaks are accepted, also with an unknown extra field', async () => {
    for (const good of [LIVE_EXAMPLE, six, CATALOGUE_EXAMPLE, row({}), data({ later: 1 }), liveAnswer([{ name: '😀'.repeat(120), description: 'x' }])]) {
      expect(await live(fakeFetch(() => json(good)))('x')).toMatchObject({ ok: true });
    }
  });

  test.each<[string, any]>([
    ['1.0 that claims the catalogue', data({ product_source: 'catalogue' })],
    ['1.1 that claims the model', data({ product_source: 'model_suggestion' }, CATALOGUE_EXAMPLE)],
    ['unknown version', { ...LIVE_EXAMPLE, schema_version: '2.0' }],
    ['unknown source', data({ product_source: 'toString' })],
    ['returned count too high', data({ returned_n: 4 })],
    ['requested count of three', data({ requested_n: 3, shortfall_reason: null })],
    ['shortfall without a reason', data({ shortfall_reason: null })],
    ['reason without a shortfall', data({ shortfall_reason: 'Few.' }, six)],
    ['seven products', data({ returned_n: 7, products: [...six.data.products, { ...six.data.products[0], rank: 7, name: 'Item 7' }] }, six)],
    ['empty catalogue answer', data({ returned_n: 0, products: [] }, CATALOGUE_EXAMPLE)],
    ['ranks out of order', row({ rank: 3 })],
    ['blank name', row({ name: '  ' })],
    ['missing description', row({ description: undefined })],
    ['name of 121 characters', row({ name: 'x'.repeat(121) })],
    ['missing reason', row({ reason: null })],
    ['a row that is null', data({ products: [LIVE_EXAMPLE.data.products[0], null, LIVE_EXAMPLE.data.products[2]] })],
    ['the same product twice', row({ name: ` ${LIVE_EXAMPLE.data.products[0].name.toUpperCase()}` })],
    ['products not a list', data({ products: {} })],
    ['bad request ID', { ...LIVE_EXAMPLE, request_id: 'abc' }],
    ['an error beside the data', { ...LIVE_EXAMPLE, error: { code: 'X', message: 'y', retryable: false } }],
    ['no provider mode', data({ provider_mode: undefined })],
    ['no data', { ...LIVE_EXAMPLE, data: null }],
  ])('rejects %s, whole, as a controlled error', async (_why, body) => {
    const result = await live(fakeFetch(() => json(body)))('x');
    expect(result).toMatchObject({ ok: false, message: 'Starfish sent an unexpected response (HTTP 200).', retryable: false });
  });

  test('error envelopes keep the server message and retryable flag', async () => {
    expect(await live(fakeFetch(() => json(ERROR_EXAMPLE, 400)))('x')).toEqual({
      ok: false, message: ERROR_EXAMPLE.error.message, retryable: false, meta: { requestId: ERROR_EXAMPLE.request_id },
    });
    const upstream = { ...ERROR_EXAMPLE, error: { code: 'UPSTREAM_ERROR', message: 'The Claude API request timed out.', retryable: true } };
    expect(await live(fakeFetch(() => json(upstream, 502)))('x')).toMatchObject({ ok: false, message: 'The Claude API request timed out.', retryable: true });
  });

  test('connection failures and odd bodies are retryable errors, never demo results', async () => {
    const down = await live(fakeFetch(() => Promise.reject(new TypeError('Network request failed'))))('Milk for my coffee');
    expect(down).toEqual({ ok: false, message: 'Couldn’t reach Starfish. Check your connection.', retryable: true });
    const html = await live(fakeFetch(() => new Response('<html>bad gateway</html>', { status: 502 })))('x');
    expect(html).toMatchObject({ ok: false, retryable: true });
  });

  test('a slow server times out', async () => {
    const hang = jest.fn((_u: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      init.signal!.addEventListener('abort', () => reject(new Error('aborted')));
    })) as unknown as typeof fetch;
    expect(await live(hang, { timeoutMs: 20 })('x')).toEqual({ ok: false, message: 'Starfish took too long to answer.', retryable: true });
  });

  test('the default limit is 60 s, longer than any server wait, and nothing is left running afterwards', async () => {
    jest.useFakeTimers();
    try {
      let signal!: AbortSignal;
      const hang = ((_u: string, init: RequestInit) => new Promise<Response>((_, reject) => {
        signal = init.signal!;
        signal.addEventListener('abort', () => reject(new Error('aborted')));
      })) as unknown as typeof fetch;
      const search = live(hang)('x');
      await jest.advanceTimersByTimeAsync(59_999);
      expect(signal.aborted).toBe(false);
      await jest.advanceTimersByTimeAsync(1);
      expect(await search).toMatchObject({ message: 'Starfish took too long to answer.' });
      await live(fakeFetch(() => json(LIVE_EXAMPLE)))('x');
      expect(jest.getTimerCount()).toBe(0);
    } finally {
      jest.useRealTimers();
    }
  });

  test('a time limit or lost connection while the body arrives is a failed search, not an odd answer', async () => {
    const body = (text: () => Promise<string>) => (() => Promise.resolve({ status: 200, text })) as unknown as typeof fetch;
    expect(await live(body(() => Promise.reject(new Error('reset'))))('x')).toEqual({
      ok: false, message: 'Couldn’t reach Starfish. Check your connection.', retryable: true,
    });
  });

  test('a search cancelled before or during the code read is never sent', async () => {
    const f = fakeFetch(() => json(LIVE_EXAMPLE));
    const before = new AbortController();
    before.abort();
    expect(await live(f)('x', before.signal)).toMatchObject({ ok: false, message: 'Search cancelled.' });

    const during = new AbortController();
    const read = live(f)('x', during.signal); // now waiting for storage
    during.abort();
    expect(await read).toMatchObject({ ok: false, message: 'Search cancelled.' });
    expect(f).not.toHaveBeenCalled();

    expect(await live(f)('x', new AbortController().signal)).toMatchObject({ ok: true }); // control
    expect(f).toHaveBeenCalledTimes(1);
  });

  test('cancelling after dispatch aborts the request and lets go of the caller’s signal', async () => {
    const outer = new AbortController();
    const removed = jest.spyOn(outer.signal, 'removeEventListener');
    const hang = jest.fn((_u: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      init.signal!.addEventListener('abort', () => reject(new Error('aborted')));
      outer.abort();
    })) as unknown as typeof fetch;
    expect(await live(hang)('x', outer.signal)).toMatchObject({ ok: false, message: 'Search cancelled.' });
    expect(removed).toHaveBeenCalledTimes(1);
  });

  test('stages are marked in order, and only those that happened', async () => {
    const run = async (respond: () => Response) => {
      const stages: string[] = [];
      await live(fakeFetch(respond))('x', undefined, (stage) => stages.push(stage));
      return stages;
    };
    expect(await run(() => json(LIVE_EXAMPLE))).toEqual(['dispatch', 'response', 'decoded', 'mapped']);
    expect(await run(() => json(errorAnswer('RATE_LIMITED', 'Busy.', true), 429))).toEqual(['dispatch', 'response', 'decoded']);
    await AsyncStorage.removeItem(TESTER_CODE_KEY);
    expect(await run(() => json(LIVE_EXAMPLE))).toEqual([]);
  });

  test('without an HTTPS base URL nothing is sent', async () => {
    const f = fakeFetch(() => json(LIVE_EXAMPLE));
    for (const apiBaseUrl of ['', 'http://192.168.1.5:8000']) {
      const r = await createSearch({ mode: 'live', apiBaseUrl, fetchImpl: f })('x');
      expect(r).toMatchObject({ ok: false, retryable: false });
    }
    expect(f).not.toHaveBeenCalled();
  });

  test('without a saved tester code nothing is sent and the code is asked for', async () => {
    await AsyncStorage.removeItem(TESTER_CODE_KEY);
    const f = fakeFetch(() => json(LIVE_EXAMPLE));
    expect(await live(f)('x')).toMatchObject({ ok: false, retryable: false, needsCode: true });
    expect(f).not.toHaveBeenCalled();
  });

  test('a rejected tester code asks for a new one', async () => {
    const denied = { ...ERROR_EXAMPLE, error: { code: 'UNAUTHORIZED', message: 'This tester code is missing or no longer valid.', retryable: false } };
    expect(await live(fakeFetch(() => json(denied, 401)))('x')).toMatchObject({
      ok: false, message: 'This tester code is missing or no longer valid.', retryable: false, needsCode: true,
    });
  });

  test('a mock-mode answer is an error in a live build', async () => {
    expect(await live(fakeFetch(() => json(MOCK_EXAMPLE)))('x')).toMatchObject({
      ok: false, message: 'Starfish answered from a test server, not live search.', retryable: false,
    });
  });

  test('an ok envelope with a non-200 status is not accepted', async () => {
    expect(await live(fakeFetch(() => json(LIVE_EXAMPLE, 502)))('x')).toMatchObject({ ok: false, retryable: true });
    expect(await live(fakeFetch(() => json(LIVE_EXAMPLE, 201)))('x')).toMatchObject({ ok: false, retryable: false });
  });
});

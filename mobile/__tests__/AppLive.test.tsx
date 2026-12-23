// The live build through the real UI, with fetch faked: errors, Retry, a late response after Back, adding a backend product.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { Alert, AlertButton } from 'react-native';

import { CATALOGUE_EXAMPLE, LIVE_EXAMPLE as PUBLIC_EXAMPLE, liveAnswer, MOCK_EXAMPLE } from '../__fixtures__/live';
import App from '../App';
import { STORAGE_KEY } from '../src/list';
import { saveTesterCode, TESTER_CODE_KEY } from '../src/search';

const mockFetch = jest.fn();
const mockLines: string[] = [];

jest.mock('../src/search', () => {
  const actual = jest.requireActual('../src/search');
  return {
    ...actual,
    SEARCH_MODE: 'live',
    search: actual.createSearch({ mode: 'live', apiBaseUrl: 'https://api.example.test', fetchImpl: (...a: unknown[]) => mockFetch(...a) }),
  };
});

jest.mock('../src/timing', () => {
  const actual = jest.requireActual('../src/timing');
  return { ...actual, timing: actual.createTiming({ build: 'test-build', write: (line: string) => mockLines.push(line) }) };
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const reply = (body: unknown, status = 200) => () => Promise.resolve(json(body, status));

beforeEach(async () => {
  await AsyncStorage.clear();
  await saveTesterCode('tester-123');
  mockFetch.mockReset();
  mockLines.length = 0;
});
afterEach(() => jest.restoreAllMocks());

async function openAndSubmit(text: string) {
  await render(<App />);
  await screen.findByText('Your list is empty');
  await fireEvent.press(screen.getByLabelText('Add item'));
  expect(screen.getByText('Ask Starfish AI')).toBeTruthy();
  const field = screen.getByPlaceholderText('What do you need?');
  await fireEvent.changeText(field, text);
  expect(mockFetch).not.toHaveBeenCalled(); // typing alone makes no request
  await fireEvent(field, 'submitEditing');
}

test('adds a product returned by the backend, in backend wording', async () => {
  mockFetch.mockImplementation(reply(PUBLIC_EXAMPLE));
  await openAndSubmit('  Something creamy for breakfast, not too sweet ');
  expect(await screen.findByText('Starfish suggests 3 products for “Something creamy for breakfast, not too sweet”')).toBeTruthy();
  expect(mockFetch).toHaveBeenCalledTimes(1);
  expect(JSON.parse(mockFetch.mock.calls[0][1].body)).toEqual({ prompt: 'Something creamy for breakfast, not too sweet', top_n: 6 });
  expect(screen.getByText('A creamy oat milk made for coffee and cereal.')).toBeTruthy();

  await fireEvent.press(screen.getByLabelText(/^Add Oatly Oat Milk Barista Edition/));
  expect(screen.getByText('Added Oatly Oat Milk Barista Edition')).toBeTruthy();
  expect(screen.getByText('A creamy oat milk made for coffee and cereal.')).toBeTruthy();
});

test('a catalogue answer (contract 1.1) shows its pack, can be added and survives a restart', async () => {
  await AsyncStorage.removeItem(TESTER_CODE_KEY);
  mockFetch.mockImplementation(reply(CATALOGUE_EXAMPLE));
  await openAndSubmit('Tim Tam Double Coat 200g');
  await fireEvent.changeText(await screen.findByLabelText('Tester code'), 'tester-123'); // asked for first, as before
  await fireEvent.press(screen.getByText('Save code and search'));
  expect(await screen.findByText(/^Starfish suggests 1 product /)).toBeTruthy();
  expect(screen.getByText('Double Coat chocolate biscuits, 200 g pack.')).toBeTruthy();

  await fireEvent.press(screen.getByLabelText(/^Add Arnott's Tim Tam Double Coat/));
  expect(screen.getByText("Added Arnott's Tim Tam Double Coat")).toBeTruthy();
  const stored = JSON.parse((await AsyncStorage.getItem(STORAGE_KEY))!);
  expect(stored).toMatchObject([{ name: "Arnott's Tim Tam Double Coat", detail: 'Double Coat chocolate biscuits, 200 g pack.' }]);

  await screen.unmount();
  await render(<App />);
  expect(await screen.findByText("Arnott's Tim Tam Double Coat")).toBeTruthy();
  expect(screen.getByText('Double Coat chocolate biscuits, 200 g pack.')).toBeTruthy();
});

test('an empty success is "No close matches", not an error', async () => {
  mockFetch.mockImplementation(reply(liveAnswer([])));
  await openAndSubmit('zzqx');
  expect(await screen.findByText('No close matches for “zzqx”')).toBeTruthy();
  expect(screen.queryByText('Search didn’t work')).toBeNull();
  expect(screen.getByText('Add “Zzqx” as written')).toBeTruthy();
});

test('a retryable error envelope keeps the query and offers Retry; no demo results appear', async () => {
  mockFetch.mockResolvedValueOnce(json({
    schema_version: '1.0', request_id: PUBLIC_EXAMPLE.request_id, status: 'error', data: null,
    error: { code: 'UPSTREAM_ERROR', message: 'Could not connect to the Claude API.', retryable: true },
  }, 502));
  await openAndSubmit('Milk for my coffee');
  expect(await screen.findByText('Search didn’t work')).toBeTruthy();
  expect(screen.getByText('Could not connect to the Claude API.')).toBeTruthy();
  expect(screen.getByDisplayValue('Milk for my coffee')).toBeTruthy();
  expect(screen.queryByText('Barista oat milk')).toBeNull();

  mockFetch.mockResolvedValueOnce(json(PUBLIC_EXAMPLE));
  await fireEvent.press(screen.getByText('Retry'));
  expect(await screen.findByText(/^Starfish suggests 3 products/)).toBeTruthy();
  expect(mockFetch).toHaveBeenCalledTimes(2);
});

test('a non-retryable error has no Retry', async () => {
  mockFetch.mockResolvedValue(json({
    schema_version: '1.0', request_id: PUBLIC_EXAMPLE.request_id, status: 'error', data: null,
    error: { code: 'INVALID_INPUT', message: 'prompt must be text of 1 to 2000 characters after trimming.', retryable: false },
  }, 400));
  await openAndSubmit('x');
  expect(await screen.findByText('prompt must be text of 1 to 2000 characters after trimming.')).toBeTruthy();
  expect(screen.queryByText('Retry')).toBeNull();
});

test('a late response after Back is dropped and its request aborted', async () => {
  let resolve!: (r: Response) => void;
  let signal!: AbortSignal;
  mockFetch.mockImplementation((_url: string, init: RequestInit) => {
    signal = init.signal!;
    return new Promise<Response>((r) => (resolve = r));
  });
  await openAndSubmit('Milk for my coffee');
  expect(screen.getByText('Finding products for “Milk for my coffee”…')).toBeTruthy();
  await fireEvent.press(screen.getByLabelText('Search')); // arrow while the same query is in flight
  expect(mockFetch).toHaveBeenCalledTimes(1);
  await fireEvent.press(screen.getByLabelText('Back to list'));
  expect(signal.aborted).toBe(true);
  await act(async () => resolve(json(PUBLIC_EXAMPLE)));
  expect(screen.getByText('Your list is empty')).toBeTruthy();
  expect(screen.queryByText(/Starfish suggests/)).toBeNull();
});

test('first live search asks for the tester code, then searches with it', async () => {
  await AsyncStorage.removeItem(TESTER_CODE_KEY);
  mockFetch.mockImplementation(reply(PUBLIC_EXAMPLE));
  await openAndSubmit('Milk for my coffee');
  expect(await screen.findByText('Enter the tester code you were given to use live search.')).toBeTruthy();
  expect(mockFetch).not.toHaveBeenCalled();

  await fireEvent.changeText(screen.getByLabelText('Tester code'), 'tester-123');
  await fireEvent.press(screen.getByText('Save code and search'));
  expect(await screen.findByText(/^Starfish suggests 3 products/)).toBeTruthy();
  expect(mockFetch.mock.calls[0][1].headers['X-Starfish-Tester-Code']).toBe('tester-123');
  expect(await AsyncStorage.getItem(TESTER_CODE_KEY)).toBe('tester-123');
});

test.each([
  ['offline', () => Promise.reject(new TypeError('Network request failed')), 'Couldn’t reach Starfish. Check your connection.'],
  ['mock server', reply(MOCK_EXAMPLE), 'Starfish answered from a test server, not live search.'],
  ['provider error', reply({ schema_version: '1.0', request_id: MOCK_EXAMPLE.request_id, status: 'error', data: null,
    error: { code: 'UPSTREAM_ERROR', message: 'The Claude API returned HTTP 529.', retryable: true } }, 502), 'The Claude API returned HTTP 529.'],
])('%s: clear error, Add as written still works, saved list intact', async (_name, respond, message) => {
  const saved = [{ id: 'k1', name: 'Bananas', detail: 'About 1 kg', picked: false }];
  await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
  mockFetch.mockImplementation(respond);
  await render(<App />);
  await screen.findByText('Bananas');
  await fireEvent.press(screen.getByLabelText('Add item'));
  const field = screen.getByPlaceholderText('What do you need?');
  await fireEvent.changeText(field, 'chocolate biscuits');
  await fireEvent(field, 'submitEditing');
  expect(await screen.findByText(message)).toBeTruthy();
  expect(screen.queryByText(/Starfish suggests/)).toBeNull();

  await fireEvent.press(screen.getByText('Add “Chocolate biscuits” as written'));
  expect(screen.getByText('Bananas')).toBeTruthy();
  expect(screen.getByText('Chocolate biscuits')).toBeTruthy();
  const stored = JSON.parse((await AsyncStorage.getItem(STORAGE_KEY))!);
  expect(stored.map((i: { name: string }) => i.name)).toEqual(['Bananas', 'Chocolate biscuits']);
});

const WEETBIX = (pack: string) => ({ name: 'Weet-Bix', description: `Wheat biscuits, ${pack} pack.` });
const stored = async () => JSON.parse((await AsyncStorage.getItem(STORAGE_KEY))!).map((i: any) => i.detail);
const submitAgain = async (text: string) => {
  const field = screen.getByPlaceholderText('What do you need?');
  await fireEvent.changeText(field, text);
  await fireEvent(field, 'submitEditing');
};

test('the pack on the result row is the pack on the list, also after a restart, whatever the demo catalogue says', async () => {
  mockFetch.mockImplementation(reply(liveAnswer([{ name: 'Full cream milk', description: 'Full cream dairy milk, 1 L bottle.' }])));
  await openAndSubmit('milk');
  await fireEvent.press(await screen.findByLabelText('Add Full cream milk, Full cream dairy milk, 1 L bottle., to your list'));
  expect(screen.getByText('Full cream dairy milk, 1 L bottle.')).toBeTruthy();
  await screen.unmount();
  await render(<App />);
  expect(await screen.findByText('Full cream dairy milk, 1 L bottle.')).toBeTruthy();
  expect(screen.queryByText('2 L')).toBeNull();
});

test('another pack of a listed product asks first: keep, add as well, or go back to the results', async () => {
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
  const answer = async (text: string) => act(async () => (alert.mock.lastCall![2] as AlertButton[]).find((b) => b.text === text)!.onPress!());
  await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ id: 'a', name: 'Weet-Bix', detail: 'Wheat biscuits, 575 g pack.', picked: false }]));
  mockFetch.mockImplementation(reply(liveAnswer([WEETBIX('1.2 kg')])));
  const search = async () => {
    await fireEvent.press(await screen.findByLabelText('Add item'));
    await submitAgain('Weet-Bix 1.2 kg');
    return screen.findByLabelText('Add Weet-Bix, Wheat biscuits, 1.2 kg pack., to your list'); // not "already on your list"
  };
  await render(<App />);
  await screen.findByText('Weet-Bix');

  const row = await search();
  await fireEvent.press(row);
  await fireEvent.press(row); // a second tap asks only once
  expect(alert).toHaveBeenCalledTimes(1);
  expect(alert.mock.lastCall![1]).toBe('On your list: Wheat biscuits, 575 g pack.\n\nYou chose: Wheat biscuits, 1.2 kg pack.');
  await act(async () => alert.mock.lastCall![3]!.onDismiss!());
  await fireEvent.press(row); // dismissed, so the row works again
  await answer('Keep what I have');
  expect(screen.getByText('Weet-Bix is already on your list')).toBeTruthy();
  expect(await stored()).toEqual(['Wheat biscuits, 575 g pack.']);

  await fireEvent.press(await search());
  await answer('Add as well');
  expect(screen.getByText('Added Weet-Bix')).toBeTruthy();
  expect(await stored()).toEqual(['Wheat biscuits, 575 g pack.', 'Wheat biscuits, 1.2 kg pack.']);

  // Now that exact pack is listed, so it is marked and never added twice.
  alert.mockClear();
  await fireEvent.press(screen.getByLabelText('Add item'));
  await submitAgain('Weet-Bix 1.2 kg');
  await fireEvent.press(await screen.findByLabelText('Weet-Bix, already on your list'));
  expect(alert).not.toHaveBeenCalled();
  expect(await stored()).toHaveLength(2);
});

test('a newer search wins over an older one that finishes last', async () => {
  const waiting: ((r: Response) => void)[] = [];
  mockFetch.mockImplementation(() => new Promise<Response>((r) => waiting.push(r)));
  await openAndSubmit('first');
  await submitAgain('second');
  expect(mockFetch).toHaveBeenCalledTimes(2);
  await act(async () => waiting[1](json(liveAnswer([{ name: 'Second thing', description: 'B' }]))));
  await act(async () => waiting[0](json(liveAnswer([{ name: 'First thing', description: 'A' }]))));
  expect(screen.getByText('Second thing')).toBeTruthy();
  expect(screen.queryByText('First thing')).toBeNull();
});

test('Back while the tester code is being read sends nothing', async () => {
  let release!: (code: string) => void;
  const getItem = jest.mocked(AsyncStorage.getItem); // the storage double is itself a jest.fn
  const real = getItem.getMockImplementation()!;
  getItem.mockImplementation((key) => (key === TESTER_CODE_KEY ? new Promise((r) => (release = r)) : real(key)));
  mockFetch.mockImplementation(reply(PUBLIC_EXAMPLE));
  await openAndSubmit('milk');
  await fireEvent.press(screen.getByLabelText('Back to list'));
  await act(async () => release('tester-123'));
  getItem.mockImplementation(real);
  expect(mockFetch).not.toHaveBeenCalled();
});

test('a failed save is shown and can be repeated', async () => {
  mockFetch.mockImplementation(reply(PUBLIC_EXAMPLE));
  await openAndSubmit('oats');
  const row = await screen.findByLabelText(/^Add Uncle Tobys/);
  jest.mocked(AsyncStorage.setItem).mockRejectedValueOnce(new Error('full'));
  await fireEvent.press(row);
  expect(await screen.findByText(/^Your last change isn’t saved yet/)).toBeTruthy();
  expect(mockLines.join()).toContain('"stage":"save_failed"');
  await fireEvent.press(screen.getByText('Try again'));
  expect(screen.queryByText(/^Your last change isn’t saved yet/)).toBeNull();
  expect(await stored()).toEqual(['Whole rolled oats for cooking porridge.']);
});

test('a list that cannot be opened is never overwritten', async () => {
  const saved = JSON.stringify([{ id: 'a', name: 'Bananas', detail: '1 kg', picked: false }]);
  await AsyncStorage.setItem(STORAGE_KEY, saved);
  jest.mocked(AsyncStorage.getItem).mockRejectedValueOnce(new Error('disk'));
  await render(<App />);
  expect(await screen.findByText('Your saved list couldn’t be opened. It has not been changed.')).toBeTruthy();
  await fireEvent.press(screen.getByLabelText('Add item')); // disabled: an item added now could not be saved
  expect(screen.queryByText('Ask Starfish AI')).toBeNull();
  expect(await AsyncStorage.getItem(STORAGE_KEY)).toBe(saved);
  await fireEvent.press(screen.getByText('Try again'));
  expect(await screen.findByText('Bananas')).toBeTruthy();
});

describe('opt-in timing', () => {
  const layout = { nativeEvent: { layout: { x: 0, y: 0, width: 1, height: 1 } } };
  const events = () => mockLines.map((l) => JSON.parse(l.replace('STARFISH_TIMING ', '')));
  const stages = (n: number) => events().filter((e) => e.attempt === n).map((e) => e.stage);
  const frame = () => act(() => new Promise((r) => setTimeout(r, 40)));

  test('one attempt from tap to saved, each stage once, with nothing the shopper typed or chose', async () => {
    mockFetch.mockImplementation(reply(PUBLIC_EXAMPLE));
    await openAndSubmit('secret oats');
    const n = events().at(-1).attempt;
    const row = await screen.findByLabelText(/^Add Chobani/);
    await fireEvent(row, 'layout', layout);
    await frame();
    await fireEvent(row, 'layout', layout); // a later layout must not move the measurement
    await frame();
    await fireEvent.press(row);
    await fireEvent(screen.getByLabelText('Picked: Chobani Plain Greek Yogurt').parent!, 'layout', layout);
    await frame();
    expect(stages(n).sort()).toEqual(
      ['submit', 'dispatch', 'response', 'decoded', 'mapped', 'usable', 'pick', 'save_complete', 'list_visible'].sort());
    const all = events().filter((e) => e.attempt === n);
    expect(all.find((e) => e.stage === 'decoded')).toMatchObject({ request_id: PUBLIC_EXAMPLE.request_id, response_bytes: expect.any(Number) });
    expect(all.find((e) => e.stage === 'dispatch').request_bytes).toBe(JSON.stringify({ prompt: 'secret oats', top_n: 6 }).length);
    expect(mockLines.join()).not.toMatch(/secret|Chobani|yogurt|tester-123/i);
  });

  test('a superseded search and a cancelled one never become usable', async () => {
    const waiting: ((r: Response) => void)[] = [];
    mockFetch.mockImplementation(() => new Promise<Response>((r) => waiting.push(r)));
    await openAndSubmit('first');
    const n = events().at(-1).attempt;
    await submitAgain('second');
    await fireEvent.press(screen.getByLabelText('Back to list'));
    await act(async () => waiting.forEach((r) => r(json(PUBLIC_EXAMPLE))));
    await frame();
    expect(stages(n)).toEqual(expect.arrayContaining(['submit', 'superseded']));
    expect(stages(n + 1)).toEqual(expect.arrayContaining(['submit', 'cancelled']));
    expect(events().some((e) => e.stage === 'usable' || e.stage === 'terminal')).toBe(false);
  });

  test('a code-required screen ends its own attempt; the search after the code is a new one', async () => {
    await AsyncStorage.removeItem(TESTER_CODE_KEY);
    mockFetch.mockImplementation(reply(PUBLIC_EXAMPLE));
    await openAndSubmit('milk');
    const n = events().at(-1).attempt;
    const field = await screen.findByLabelText('Tester code');
    await fireEvent(screen.getByText('Search didn’t work').parent!, 'layout', layout);
    await frame();
    expect(events().at(-1)).toMatchObject({ attempt: n, stage: 'terminal', outcome: 'needs_code' });
    await fireEvent.changeText(field, 'tester-123');
    await fireEvent.press(screen.getByText('Save code and search'));
    await screen.findByText(/^Starfish suggests/);
    expect(stages(n)).toEqual(['submit', 'terminal']);
    expect(stages(n + 1).slice(0, 2)).toEqual(['submit', 'dispatch']);
  });
});

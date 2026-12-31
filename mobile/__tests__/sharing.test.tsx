// Sharing a live search is the shopper's own choice, read again for every search.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { act, fireEvent, render, screen } from '@testing-library/react-native';

import { LIVE_EXAMPLE } from '../__fixtures__/live';
import App from '../App';
import { createSearch, saveTesterCode } from '../src/search';
import { loadSharing, NOTICE_TEXT, saveSharing, SHARING_HEADER, SHARING_KEY } from '../src/sharing';

let mockMode = 'live';
jest.mock('../src/search', () =>
  Object.defineProperty({ ...jest.requireActual('../src/search') }, 'SEARCH_MODE', { get: () => mockMode }));

const calls: Record<string, string>[] = [];
const fetchImpl = ((_url: string, init: RequestInit) => {
  calls.push(init.headers as Record<string, string>);
  return Promise.resolve(new Response(JSON.stringify(LIVE_EXAMPLE), { status: 200 }));
}) as typeof fetch;
const live = createSearch({ mode: 'live', apiBaseUrl: 'https://api.example.test', fetchImpl });
const signal = () => calls.at(-1)![SHARING_HEADER];

beforeEach(async () => {
  mockMode = 'live';
  calls.length = 0;
  await AsyncStorage.clear();
  await saveTesterCode('tester-123');
});

test('nothing is said until sharing is turned on, and turning it off counts from the next search', async () => {
  await live('milk');
  expect(calls[0]).not.toHaveProperty(SHARING_HEADER);
  await saveSharing(true);
  await live('milk');
  expect(signal()).toBe('v1');
  await saveSharing(false);
  await live('milk');
  expect(signal()).toBeUndefined();
});

test.each(['v0', 'true', '', '{"on":true}'])('a choice made under other words (%s) is not consent', async (stored) => {
  await AsyncStorage.setItem(SHARING_KEY, stored);
  await live('milk');
  expect(signal()).toBeUndefined();
});

test('a choice that cannot be read means no, and the search still runs', async () => {
  await saveSharing(true);
  const storage = jest.mocked(AsyncStorage.getItem); // already a mock: see jest.setup.js
  const read = storage.getMockImplementation()!;
  storage.mockImplementation((key) => (key === SHARING_KEY ? Promise.reject(new Error('disk')) : read(key)));
  const result = await live('milk').finally(() => storage.mockImplementation(read));
  expect(result.ok).toBe(true);
  expect(signal()).toBeUndefined();
});

test('a search cancelled while the choice is read sends nothing', async () => {
  await saveSharing(true);
  const controller = new AbortController();
  const pending = live('milk', controller.signal);
  controller.abort();
  expect(await pending).toMatchObject({ ok: false, message: 'Search cancelled.' });
  expect(calls).toHaveLength(0);
});

test('demo search never reads the choice or the network', async () => {
  await saveSharing(true);
  const read = jest.mocked(AsyncStorage.getItem);
  read.mockClear();
  await createSearch({ mode: 'demo', demoDelayMs: 0, fetchImpl })('milk');
  expect(calls).toHaveLength(0);
  expect(read).not.toHaveBeenCalled();
});

async function openSearch() {
  await render(<App />);
  await fireEvent.press(await screen.findByLabelText('Add item'));
}

test('the switch starts off, says who reads what and for how long, and is remembered', async () => {
  await openSearch();
  const control = await screen.findByLabelText('Share searches to improve Starfish');
  expect(control.props.value).toBe(false);
  expect(screen.getByText(NOTICE_TEXT)).toBeTruthy();
  expect(NOTICE_TEXT).toContain('14 days');
  await fireEvent(control, 'valueChange', true);
  expect(await loadSharing()).toBe(true);
  await screen.unmount();
  await openSearch();
  await act(async () => {});
  expect(screen.getByLabelText('Share searches to improve Starfish').props.value).toBe(true);
});

test('a choice that cannot be saved is shown as not made', async () => {
  await openSearch();
  const control = await screen.findByLabelText('Share searches to improve Starfish');
  jest.mocked(AsyncStorage.setItem).mockRejectedValueOnce(new Error('full'));
  await fireEvent(control, 'valueChange', true);
  expect(await screen.findByText('That choice couldn’t be saved. Try again.')).toBeTruthy();
  expect(screen.getByLabelText('Share searches to improve Starfish').props.value).toBe(false);
});

test('the demo app does not offer it', async () => {
  mockMode = 'demo';
  await openSearch();
  expect(screen.queryByLabelText('Share searches to improve Starfish')).toBeNull();
});

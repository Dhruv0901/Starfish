import AsyncStorage from '@react-native-async-storage/async-storage';

import {
  addItem, AS_TYPED, findOpen, loadItems, openNamed, removeItem, restoreItem, SAMPLE_ITEMS, saveItems, STORAGE_KEY, toggleItem, UNREADABLE_KEY,
} from '../src/list';

beforeEach(() => AsyncStorage.clear());

test('adds to the bottom; an unpicked match by normalised name is not added twice', () => {
  const first = addItem(SAMPLE_ITEMS, { name: 'Barista oat milk', detail: '1 L' }, 'n1');
  expect(first.existed).toBe(false);
  expect(first.items.at(-1)).toEqual({ id: 'n1', name: 'Barista oat milk', detail: '1 L', picked: false });

  const again = addItem(first.items, { name: '  barista   OAT milk ', detail: '1 L' }, 'n2');
  expect(again).toEqual({ items: first.items, id: 'n1', existed: true });
});

test('a picked product can be added again for a new purchase', () => {
  // Bananas is picked in the sample data.
  const r = addItem(SAMPLE_ITEMS, { name: 'Bananas', detail: 'About 1 kg' }, 'n1');
  expect(r.existed).toBe(false);
  expect(r.items.filter((i) => i.name === 'Bananas')).toHaveLength(2);
});

test('remove then restore keeps position and picked state', () => {
  const items = toggleItem(SAMPLE_ITEMS, 's3');
  const { items: without, removed } = removeItem(items, 's3');
  expect(without.map((i) => i.id)).toEqual(['s1', 's2', 's4']);
  expect(restoreItem(without, removed!)).toEqual(items);
  expect(removeItem(items, 'missing').removed).toBeUndefined();
});

test('persists items, order and picked state', async () => {
  const items = toggleItem(SAMPLE_ITEMS, 's2');
  await saveItems(items);
  expect(await loadItems()).toEqual(items);
});

test('a fresh install or unreadable storage loads as an empty list', async () => {
  expect(await loadItems()).toEqual([]);
  await AsyncStorage.setItem(STORAGE_KEY, '{not json');
  expect(await loadItems()).toEqual([]);
  await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify([{ id: 1 }, SAMPLE_ITEMS[0]]));
  expect(await loadItems()).toEqual([SAMPLE_ITEMS[0]]);
});

test('the same name in another pack is a different thing, and an identical one is not', () => {
  const small = { name: 'Weet-Bix', detail: 'Wheat biscuits, 575 g pack.' };
  const large = { name: 'Weet-Bix', detail: 'Wheat biscuits, 1.2 kg pack.' };
  const one = addItem([], small, 'n1').items;
  expect(findOpen(one, large)).toBeUndefined();
  expect(openNamed(one, 'WEET-BIX').map((i) => i.id)).toEqual(['n1']);
  const two = addItem(one, large, 'n2');
  expect(two).toMatchObject({ existed: false, items: [{ id: 'n1' }, { id: 'n2', detail: large.detail }] });
  expect(addItem(two.items, large, 'n3')).toMatchObject({ existed: true, id: 'n2' });
  expect(addItem(toggleItem(two.items, 'n2'), large, 'n3')).toMatchObject({ existed: false }); // bought, so it can be bought again
});

test('text added as typed has no details, so a matching name is enough', () => {
  const saved = addItem([], { name: 'Weet-Bix', detail: 'Wheat biscuits, 575 g pack.' }, 'n1').items;
  expect(addItem(saved, { name: 'weet-bix', detail: AS_TYPED }, 'n2')).toMatchObject({ existed: true, id: 'n1' });
});

test('a list that cannot be read is reported, not mistaken for an empty one', async () => {
  jest.mocked(AsyncStorage.getItem).mockRejectedValueOnce(new Error('disk'));
  await expect(loadItems()).rejects.toThrow('disk');
});

test('what cannot be parsed is kept aside before the next save replaces it', async () => {
  const raw = JSON.stringify([{ id: 1 }, SAMPLE_ITEMS[0]]);
  await AsyncStorage.setItem(STORAGE_KEY, raw);
  await loadItems();
  expect(await AsyncStorage.getItem(UNREADABLE_KEY)).toBe(raw);
  await AsyncStorage.clear();
  await saveItems(SAMPLE_ITEMS);
  await loadItems();
  expect(await AsyncStorage.getItem(UNREADABLE_KEY)).toBeNull(); // control: a good list leaves no copy
});

test('a slow early write cannot undo a later one, and a failed write says so without blocking the next', async () => {
  const real = jest.mocked(AsyncStorage.setItem).getMockImplementation()!; // the storage double is itself a jest.fn
  jest.mocked(AsyncStorage.setItem)
    .mockImplementationOnce(async (k, v) => {
      await new Promise((r) => setTimeout(r, 30));
      await real(k, v);
    })
    .mockRejectedValueOnce(new Error('full'));
  const results = await Promise.all([saveItems(SAMPLE_ITEMS), saveItems([]), saveItems(SAMPLE_ITEMS.slice(0, 2))]);
  expect(results).toEqual([true, false, true]);
  expect(await loadItems()).toEqual(SAMPLE_ITEMS.slice(0, 2));
});

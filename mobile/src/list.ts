// Shopping list rules and on-device persistence. Pure functions; App.tsx owns the state.
import AsyncStorage from '@react-native-async-storage/async-storage';

import { normalizeName } from './catalog';

export type Item = { id: string; name: string; detail: string; picked: boolean };
export type Removed = { item: Item; index: number };

export const STORAGE_KEY = 'starfish.list.v1';
export const UNREADABLE_KEY = 'starfish.list.v1.unreadable'; // the raw text of a list that could not be fully read
export const AS_TYPED = 'Added as typed'; // the detail of an item that never had one

// The mockup's rows. Test data only: a fresh install starts empty.
export const SAMPLE_ITEMS: Item[] = [
  { id: 's1', name: 'Bananas', detail: 'About 1 kg', picked: true },
  { id: 's2', name: 'Free-range eggs', detail: '12 pack', picked: false },
  { id: 's3', name: 'Sourdough loaf', detail: '750 g', picked: false },
  { id: 's4', name: 'Baby spinach', detail: '120 g bag', picked: false },
];

type Entry = { name: string; detail: string };
const same = (a: string, b: string) => normalizeName(a) === normalizeName(b);

/** Unpicked rows with this name, whatever their details. Picked rows don't count, so a product can be bought again. */
export const openNamed = (items: Item[], name: string) => items.filter((i) => !i.picked && same(i.name, name));

/** The unpicked row that is this very thing: same name and details. Typed text has no details, so its name is enough. */
export const findOpen = (items: Item[], { name, detail }: Entry) =>
  openNamed(items, name).find((i) => detail === AS_TYPED || same(i.detail, detail));

/** Adds a row unless the same thing is already open. Ask the shopper first when openNamed() has other details. */
export function addItem(items: Item[], product: Entry, id: string) {
  const existing = findOpen(items, product);
  if (existing) return { items, id: existing.id, existed: true };
  return { items: [...items, { id, name: product.name.trim(), detail: product.detail, picked: false }], id, existed: false };
}

export const toggleItem = (items: Item[], id: string) => items.map((i) => (i.id === id ? { ...i, picked: !i.picked } : i));

export function removeItem(items: Item[], id: string): { items: Item[]; removed?: Removed } {
  const index = items.findIndex((i) => i.id === id);
  if (index < 0) return { items };
  return { items: items.filter((i) => i.id !== id), removed: { item: items[index], index } };
}

export function restoreItem(items: Item[], { item, index }: Removed) {
  const next = items.slice();
  next.splice(Math.min(index, next.length), 0, item);
  return next;
}

const isItem = (v: any): v is Item =>
  v && typeof v.id === 'string' && typeof v.name === 'string' && typeof v.detail === 'string' && typeof v.picked === 'boolean';

/** Rejects when storage cannot be read. The caller must not save then: an empty list would replace a good one. */
export async function loadItems(): Promise<Item[]> {
  const raw = await AsyncStorage.getItem(STORAGE_KEY);
  if (raw == null) return [];
  let items: Item[] = [];
  let whole = false;
  try {
    const parsed = JSON.parse(raw);
    items = Array.isArray(parsed) ? parsed.filter(isItem) : [];
    whole = Array.isArray(parsed) && items.length === parsed.length;
  } catch {
    // whole stays false
  }
  if (!whole) await AsyncStorage.setItem(UNREADABLE_KEY, raw); // the next save drops what could not be read
  return items;
}

let writing: Promise<unknown> = Promise.resolve();

/** Whether the list was stored. Writes run one after another, so an earlier one can never undo a later one. */
export function saveItems(items: Item[]): Promise<boolean> {
  const done = writing.then(() => AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(items))).then(() => true, () => false);
  writing = done;
  return done;
}

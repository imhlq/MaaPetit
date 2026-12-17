import { create } from 'zustand';
import { useAccountStateStore } from './accountStateStore';
import { useRadar } from './radarStore';
import { readCodex, readCooking, type Collection, type Ingredients, type Member } from '@/services/petitMemory';

export const sections = {
  creature: [101, 102, 103], crop: [301], flower: [302], cooking: [401],
};
export type Book = keyof typeof sections;
export const activeRole = () => useAccountStateStore.getState().data?.account_key ?? null;
export const useRole = () => useAccountStateStore(s => s.data?.account_key ?? null);
const storage = (role: string) => 'maapetit.collection.v2.' + role;

export function validateCollection(data: Collection) {
  const seen = new Set<number>();
  if (typeof data.catalog !== 'string' || !data.catalog || !Array.isArray(data.members) || !Number.isFinite(Date.parse(data.captured)) || !data.members?.length)
    throw new Error('invalid collection');
  if (data.goods !== undefined && !Array.isArray(data.goods)) throw new Error('invalid goods');
  for (const item of [...data.members, ...(data.goods ?? [])]) {
    if (typeof item.name !== 'string' || !item.name || !Number.isSafeInteger(item.id) || seen.has(item.id) || !Number.isSafeInteger(item.sub)
      || (item.unlocked !== null && typeof item.unlocked !== 'boolean')) throw new Error('invalid member');
    seen.add(item.id);
  }
  return data;
}

function restore(role: string | null): Collection | null {
  if (!role) return null;
  try {
    const value = localStorage.getItem(storage(role));
    if (!value) return null;
    const data = validateCollection(JSON.parse(value));
    return data.verifiedUid && data.verifiedUid === useAccountStateStore.getState().data?.uid ? data : null;
  } catch { return null; }
}

type Snapshot = {
  data: Collection | null; busy: boolean; duration: number; saved: boolean;
  pantry?: { counts: Ingredients; captured: string; catalog: string; bookUnavailable?: boolean };
};
export const useCollection = create<Snapshot>(() => ({
  data: restore(activeRole()), busy: false, duration: 0, saved: false,
}));

let generation = 0;
let pending: Promise<Collection> | undefined;
useRadar.subscribe((next, prev) => {
  if (prev.ready && !next.ready) {
    generation++;
    // Only a verified saved book may survive a kernel switch. Pantry counts
    // are specific to the session and must be reloaded after reconnecting.
    useCollection.setState({ data: restore(activeRole()), pantry: undefined, duration: 0, saved: false });
  }
});
useAccountStateStore.subscribe((next, prev) => {
  const role = next.data?.account_key ?? null;
  if (role === (prev.data?.account_key ?? null) && next.data?.uid === prev.data?.uid) return;
  generation++;
  useCollection.setState({ data: restore(role), pantry: undefined, duration: 0, saved: false });
});

export function syncCollection(section: 'codex' | 'cooking' = 'codex'): Promise<Collection> {
  if (!useRadar.getState().ready) return Promise.reject(new Error('unavailable'));
  if (pending) return pending;
  const started = performance.now();
  useCollection.setState({ busy: true });
  pending = (async () => {
    const accounts = useAccountStateStore.getState();
    const role = (await accounts.refresh()).account_key ?? null;
    if (!useRadar.getState().ready) throw new Error('unavailable');
    const version = generation;
    // Inventory is session-only. Never serialize it with saved book progress.
    let pantry = useCollection.getState().pantry;
    let data: Collection;
    if (section === 'cooking') {
      const { ingredients, bookUnavailable, ...book } = await readCooking();
      if (!ingredients || !book.catalog || !Number.isFinite(Date.parse(book.captured)))
        throw new Error('incomplete cooking snapshot');
      data = bookUnavailable ? book : validateCollection(book);
      pantry = { counts: ingredients, captured: data.captured, catalog: data.catalog,
        bookUnavailable: bookUnavailable || !data.members.some(m => m.sub === 401 && m.unlocked !== null) };
    } else {
      data = validateCollection(await readCodex());
      if (pantry?.catalog !== data.catalog) pantry = undefined;
      else if (pantry && data.members.some(m => m.sub === 401 && m.unlocked !== null))
        pantry = { ...pantry, bookUnavailable: false };
    }
    await accounts.refresh();
    if (version !== generation || activeRole() !== role) throw new Error('role changed');
    if (section === 'cooking' && pantry?.bookUnavailable) {
      useCollection.setState({ pantry });
      return data;
    }
    let saved = false;
    // The saved account index can be stale. Persist only with live corroboration.
    if (role && data.verifiedUid && data.verifiedUid === useAccountStateStore.getState().data?.uid) {
      try { localStorage.setItem(storage(role), JSON.stringify(data)); saved = true; }
      catch { /* Still show the validated session result. */ }
    }
    useCollection.setState({ data, pantry, duration: Math.round(performance.now() - started), saved });
    return data;
  })().finally(() => { pending = undefined; useCollection.setState({ busy: false }); });
  return pending;
}

export function projectBook<T extends string | number>(
  data: Collection | null, book: Book, resolve: (item: Member) => T | undefined,
) {
  const unlocked = new Set<T>(), locked = new Set<T>();
  let unknown = 0, total = 0, missing = 0;
  const found = new Set<number>();
  for (const item of data?.members ?? []) {
    if (!sections[book].includes(item.sub)) continue;
    found.add(item.sub);
    total++;
    const id = resolve(item);
    if (id === undefined || item.unlocked === null) unknown++;
    else (item.unlocked ? unlocked : locked).add(id);
  }
  for (const sub of sections[book]) if (!found.has(sub)) missing++;
  return { unlocked, locked, total, unknown, missing };
}

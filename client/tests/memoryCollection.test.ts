import { expect, it, vi, afterEach, beforeEach } from 'vitest';
import { useRadar } from '../src/stores/radarStore';
import { creatures } from '../src/utils/handbookCreatures';
import { CUISINE_RECIPES } from '../src/utils/cuisineRecipes';
import { CROP_CATALOG } from '../src/utils/cropPlantingData';
import { flowerTargets, getFlowerDetails } from '../src/utils/handbookFlowers';
import { CROP_PRICE_RANGES } from '../src/services/aggregatorService';
import { projectBook, syncCollection, useCollection, validateCollection } from '../src/stores/collectionStore';
import { useAccountStateStore, type AccountView } from '../src/stores/accountStateStore';
import { readCodex, readCooking } from '../src/services/petitMemory';

vi.mock('../src/services/petitMemory', () => ({ readCodex: vi.fn(), readCooking: vi.fn() }));
// Public SDK contract only. The live catalog belongs to the independent service.
const sections = [[101, 139], [102, 96], [103, 82], [301, 85], [302, 93], [401, 157]];
const members = sections.flatMap(([sub, count]) => Array.from({length: count}, (_, i) => ({
  sub, id: sub * 1000 + i, name: 'fixture-' + sub + '-' + i,
  unlocked: i === 0 ? null : i % 2 === 0,
})));
const data = { catalog: 'test', captured: '2026-12-12T00:00:00Z', members };
beforeEach(() => { useRadar.setState({ checked: true, ready: true }); });
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks(); });

it('discards in-flight data when the service is removed and does not query in standard mode', async () => {
  const info = {account_key:'uninstall', uid:'123456789'} as AccountView;
  useAccountStateStore.setState({data:info,refresh:async () => info});
  vi.mocked(readCooking).mockResolvedValueOnce({...data, ingredients: {41001: 1}});
  await syncCollection('cooking');
  expect(useCollection.getState().pantry).toBeDefined();
  vi.mocked(readCodex).mockImplementationOnce(async () => {
    useRadar.setState({ ready: false });
    return data;
  });
  await expect(syncCollection()).rejects.toThrow();
  expect(useCollection.getState().pantry).toBeUndefined();
  expect(useCollection.getState().data).toBeNull();
  await expect(syncCollection()).rejects.toThrow('unavailable');
  expect(readCodex).toHaveBeenCalledTimes(1);
});

it('validates 652 distinct entries and keeps the unsupported crop preview-only', () => {
  expect(validateCollection(data).members).toHaveLength(652);
  expect(() => validateCollection({...data,members:[...members,members[0]]})).toThrow();
  expect(new Set(creatures.map(c => Number(c.id))).size).toBeGreaterThanOrEqual(317);
  expect(new Set(CROP_CATALOG.flatMap(c => c.fruits.map(f => f.id))).size).toBeGreaterThanOrEqual(85);
  const flowers = [...flowerTargets.values()].map(t => getFlowerDetails(t.family, t.color)?.itemId);
  expect(new Set(flowers.filter(Boolean)).size).toBeGreaterThanOrEqual(93);
  expect(new Set(CUISINE_RECIPES.map(r => r.id)).size).toBeGreaterThanOrEqual(157);
  expect(Object.keys(CROP_PRICE_RANGES)).toHaveLength(13);
  expect(CROP_PRICE_RANGES).not.toHaveProperty('百香果');
});

it('coalesces sync, retains unknowns, never scans for navigation and discards switched accounts', async () => {
  const setItem = vi.fn();
  vi.stubGlobal('localStorage', { getItem: () => null, setItem });
  const a = {account_key:'a', uid:'123456789'} as AccountView;
  useAccountStateStore.setState({data:a,refresh:async () => useAccountStateStore.getState().data!});
  vi.mocked(readCodex).mockResolvedValue(data);
  const first = syncCollection();
  expect(syncCollection()).toBe(first);
  await first;
  expect(setItem).not.toHaveBeenCalled();
  const times = [];
  for (let i=0; i<50; i++) {
    const start = performance.now();
    for (const book of ['creature','crop','flower','cooking'] as const) {
      const view = projectBook(useCollection.getState().data,book,m => m.id);
      expect(view.total).toBe(view.unlocked.size + view.locked.size + view.unknown);
      expect(view.unknown).toBe(book === 'creature' ? 3 : 1);
    }
    times.push(performance.now()-start);
  }
  console.info('four projections P95 ms', times.sort((x,y) => x-y)[47]);
  expect(times[47]).toBeLessThan(20);
  expect(readCodex).toHaveBeenCalledTimes(1);
  vi.mocked(readCodex).mockImplementationOnce(async () => {
    useAccountStateStore.setState({data:{...a,account_key:'b'}});
    return data;
  });
  await expect(syncCollection()).rejects.toThrow('role changed');
  expect(useCollection.getState().data).toBeNull();
  expect(setItem).not.toHaveBeenCalled();
});

it('shares one cooking request, retains inventory across book syncs and clears it on role change', async () => {
  const a = {account_key:'cook', uid:'123456789'} as AccountView;
  useAccountStateStore.setState({data:a,refresh:async () => useAccountStateStore.getState().data!});
  vi.mocked(readCooking).mockResolvedValue({...data, ingredients: {41001: 3}});
  vi.mocked(readCodex).mockResolvedValue(data);
  const first = syncCollection('cooking');
  expect(syncCollection('cooking')).toBe(first);
  await first;
  expect(useCollection.getState().data).not.toHaveProperty('ingredients');
  await syncCollection();
  expect(useCollection.getState().pantry?.counts).toEqual({41001: 3});
  expect(readCooking).toHaveBeenCalledTimes(1);
  vi.mocked(readCooking).mockRejectedValueOnce('game');
  await expect(syncCollection('cooking')).rejects.toBe('game');
  expect(useCollection.getState().pantry?.counts).toEqual({41001: 3});
  useAccountStateStore.setState({data:{...a,account_key:'different'}});
  expect(useCollection.getState().pantry).toBeUndefined();
});

it('allows inventory-only planning without carrying over unverified unlocks', async () => {
  const account = {account_key:'inventory', uid:'111222333'} as AccountView;
  useAccountStateStore.setState({data:account,refresh:async () => account});
  vi.mocked(readCooking).mockResolvedValueOnce({...data, ingredients: {30161: 4}, members: [], bookUnavailable: true});
  await syncCollection('cooking');
  expect(useCollection.getState().pantry?.bookUnavailable).toBe(true);
  expect(useCollection.getState().data).toBeNull();
  vi.mocked(readCodex).mockResolvedValueOnce(data);
  await syncCollection();
  expect(useCollection.getState().pantry?.bookUnavailable).toBe(false);
  expect(useCollection.getState().pantry?.counts).toEqual({30161: 4});
  expect(readCooking).toHaveBeenCalledTimes(1);
});

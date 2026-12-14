import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { assertFresh, dispatch, ledgerKey, makeRequests, phase, preview, quoteId } from '../src/components/aggregator/memoryPublish';
import { extractOwnerEntriesFromMutationResponse } from '../src/components/aggregator/aggregatorUtils';

const start = '2026-12-12T13:57:24+08:00';
const capture = { start, end: start, session: 'fixture' };
const market = { ...capture, quotes: [{ cropName: '小麦', price: 6 }, { cropName: '水稻', price: 16 }, { cropName: '辣椒', price: 17 }] };
const shop = { ...capture, names: ['街头邮箱', '藤编脏衣篓'], skipped: 2, uncounted: 1 };
const identity = { starCode: 'AB12CD34', authorName: 'fixture', authorUid: '123456789' };
const { lines } = preview({ market, shop }, Date.parse(start));
const success = { action: 'create_shop_items_batch' as const, data: [{id: 1}, {id: 2}], ownerToken: 'test', upstreamStatus: 200 };
beforeEach(() => {
  vi.useFakeTimers(); vi.setSystemTime(Date.parse(start));
  const storage = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => storage.get(k) ?? null, setItem: (k: string, v: string) => storage.set(k, v),
  });
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

it('one batch and three tickets, correct ownership, filters individual prior successes', async () => {
  expect(makeRequests(lines, identity, 'fixture')).toHaveLength(4);
  const send = vi.fn().mockResolvedValue(success);
  const remember = vi.fn();
  const run = () => dispatch(lines, identity, 'fixture', () => true, send, remember, vi.fn());
  await dispatch(lines.slice(-1), identity, 'fixture', () => true, send, remember, vi.fn());
  await run(); await run();
  expect(send).toHaveBeenCalledTimes(5);
  expect(send.mock.calls[1][0].data.itemNames).toEqual([shop.names[0]]);
  expect(remember.mock.calls[1][0]).toBe('shop_items');
  expect(extractOwnerEntriesFromMutationResponse(success)).toHaveLength(2);
  const key = await ledgerKey(identity.starCode, lines[0]);
  expect(phase(key)).toBe('success');
  expect(phase(await ledgerKey('ZX98YX76', lines[0]))).toBe('pending');
  expect(phase(await ledgerKey(identity.starCode, { ...lines[0], price: 7 }))).toBe('pending');
});

it('blocks ambiguous results after transport interruption and restart, retries explicit rejection only', async () => {
  const send = vi.fn().mockRejectedValueOnce(Error('timeout')).mockRejectedValueOnce({code: 'MUTATION_REJECTED'}).mockResolvedValue(success);
  const run = () => dispatch(lines, identity, 'fixture', () => true, send, vi.fn(), vi.fn());
  await run();
  const key = await ledgerKey(identity.starCode, lines[4]);
  expect(phase(key)).toBe('unknown');
  localStorage.setItem(key, 'sending');
  expect(phase(key)).toBe('unknown');
  await run(); await run();
  expect(send).toHaveBeenCalledTimes(5);
  expect(send.mock.calls.filter(([r]) => r.action === 'create_shop_items_batch')).toHaveLength(1);
  expect(send.mock.calls[4][0].data.additionalData.cropName).toBe('小麦');
});

it('isolates unavailable sections, refuses changed game session, membership, stock and periods', () => {
  expect(preview({market, shop: {...shop, home:false}}).lines).toHaveLength(3);
  expect(preview({shop}).lines).toHaveLength(2);
  expect(() => preview({market, shop:{...shop,session:'other'}})).toThrow();
  for (const current of [lines.slice(0,-1), lines.map(r => ({...r,session:'other'})), lines.slice(1)])
    expect(() => assertFresh(lines,current)).toThrow();
  vi.setSystemTime(Date.parse('2026-12-12T20:00:00+08:00'));
  expect(() => assertFresh(lines,lines)).toThrow();
});

it('never selects anonymous alternatives, rechecks all three verified prices regardless of order', () => {
  const first = market.quotes;
  const second = first.map(q => ({ ...q, price: q.price + 1 }));
  const ambiguous = { ...market, quotes: [], choices: [first, second] };
  expect(preview({ market: ambiguous, shop }).lines).toHaveLength(2);
  const verified = { ...market, quotes: second };
  const selected = preview({ market: verified }, Date.now(), quoteId(second));
  expect(selected.lines.map(r => r.price)).toEqual(second.map(r => r.price));
  const switched = { ...market, quotes: [...second].reverse() };
  assertFresh(selected.lines, preview({ market: switched }, Date.now(), quoteId(second)).lines);
  expect(preview({ market: { ...market, quotes: [first[0], ...second.slice(1)] } },
    Date.now(), quoteId(second)).lines).toEqual([]);
  expect(preview({market: {...verified,home:false}}).lines).toEqual([]);
});

it('stops before another request if role switches', async () => {
  const send = vi.fn().mockResolvedValue(success);
  await expect(dispatch(lines,identity,'fixture', () => !send.mock.calls.length, send, vi.fn(),vi.fn())).rejects.toThrow();
  expect(send).toHaveBeenCalledTimes(1);
});

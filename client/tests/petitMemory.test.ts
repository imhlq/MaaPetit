import { describe, expect, it } from 'vitest';
import { shopSelection, marketSelection, currentQuotes } from '../src/services/petitMemory';
import { aggregatorWindowKey, normalizeAggregatorMutation } from '../src/services/aggregatorService';
import { validateShopPublishInput, validateVegetableRows, vegetableRequests } from '../src/components/aggregator/aggregatorUtils';
import { buildPublishDraftIfDirty, retainUnsentVegetableRows } from '../src/components/aggregator/aggregatorDraft';

const market = {
  start: '2026-12-12T13:57:24+08:00', end: '2026-12-12T13:57:27+08:00',
  quotes: [{ cropName: '小麦', price: 6 }, { cropName: '水稻', price: 16 }, { cropName: '辣椒', price: 17 }],
};
const now = Date.parse(market.end);
describe('local vegetable quotes', () => {
  it('prepares only the verified prices and the selected identity for publication', () => {
    const memoryWindow = aggregatorWindowKey('vegetable_prices', now);
    const rows = currentQuotes(market, now).map(q => ({
      starCode: 'AB12CD34', gameUid: '123456789', authorName: 'fixture', note: '',
      cropName: q.cropName, price: String(q.price), memoryWindow,
    }));
    expect(validateVegetableRows(rows)).toBeNull();
    const requests = vegetableRequests(rows, 'fixture-client').map(r => normalizeAggregatorMutation(r));
    expect(requests).toHaveLength(3);
    requests.forEach(({ path, method, body }, i) => {
      expect([method, path]).toEqual(['POST', '/tickets']);
      expect(body).toMatchObject({ additionalData: { ...market.quotes[i], unit: '碎钱' }, starCode: 'AB12CD34' });
      expect(body).not.toHaveProperty('memoryWindow');
    });
    const vegetables = retainUnsentVegetableRows(rows, 2);
    expect(buildPublishDraftIfDirty('vegetable_price', { vegetables }, {
      starCode: '', authorName: '', authorUid: '',
    })).toEqual({ channel: 'vegetable_price', vegetables: [rows[2]] });
  });
  it('keeps unsupported passion fruit out of the wire payload without losing valid peers', () => {
    const extra = { cropName: '百香果', price: 10 };
    expect(marketSelection({ ...market, quotes: [...market.quotes.slice(1), extra] }, now))
      .toEqual({ supported: market.quotes.slice(1), unsupported: [extra] });
  });
  it('rejects incomplete, stale, unknown, duplicated, or out-of-range quotes', () => {
    for (const quotes of [market.quotes.slice(1), [market.quotes[0], ...market.quotes.slice(0, 2)],
      ...[{ cropName: '未知', price: 10 }, { cropName: '水稻', price: 25 }].map(q => [market.quotes[0], q, market.quotes[2]])]) {
      expect(() => currentQuotes({ ...market, quotes }, now)).toThrow();
    }
    expect(() => currentQuotes(market, now + 120000)).toThrow();
    const end = '2026-12-12T20:00:01+08:00';
    expect(() => currentQuotes({ ...market, start: '2026-12-12T19:59:59+08:00', end }, Date.parse(end))).toThrow();
  });
});

describe('格连商店（内部）', () => {
  const shop = {
    start: '2026-12-13T05:59:54+08:00', end: '2026-12-13T05:59:58+08:00',
    names: ['街头邮箱', '藤编脏衣篓', '街头邮箱'], skipped: 1, uncounted: 2,
  };
  it('keeps a single item per name and preserves the shop day across drafts', () => {
    const selection = shopSelection(shop, Date.parse(shop.end));
    expect(selection.names).toBe('街头邮箱\n藤编脏衣篓');
    const identity = { authorName: 'fixture', authorUid: '', starCode: 'AB12CD34' };
    expect(buildPublishDraftIfDirty('shop', selection, identity)).toEqual({ channel: 'shop', ...selection, identity });
    expect(selection.memoryWindow).not.toBe(aggregatorWindowKey('shop_items', Date.parse('2026-12-13T06:00:00+08:00')));
  });
  it('rejects a capture spanning refresh or a name interpreted as two products', () => {
    const end = '2026-12-13T06:00:00+08:00';
    expect(() => shopSelection({ ...shop, end }, Date.parse(end))).toThrow();
    expect(() => shopSelection({ ...shop, names: ['A，B'] }, Date.parse(shop.end))).toThrow();
  });
});

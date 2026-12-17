import { expect, it } from 'vitest';
import { missingGoods, buyableMissing } from '../src/components/aggregator/missingGoods';
import { sortClientItems } from '../src/components/aggregator/aggregatorUtils';
import { gatherListings, canExtend } from '../src/components/aggregator/useAggregatorFeed';
import type { AggregatorFetchResponse, AggregatorListData } from '../src/types/aggregator';

it('excludes unknown, ambiguous and unlocked names, keeping exact variants', () => {
  const member = (id: number, name: string, unlocked: boolean | null) => ({id, sub: 202, name, unlocked});
  const missing = missingGoods({ catalog: 'test', captured: '', members: [member(1,'菠萝',false)],
    goods: [member(2,'桌子',false),member(3,'桌子',true),member(4,'床',null),member(5,'黑色雪地靴',false)] });
  expect([...missing]).toEqual(['菠萝','黑色雪地靴']);
  const listing = { id: 1, item_name: ' 黑色雪地靴 ', star_code: 'ABCDEF12', status: 'active' };
  expect(buyableMissing(listing, missing, '', 1)).toBe(true);
  for (const extra of [{ status:'sold_out' },{ item_count:0 },{closed_at:'today'}, {stock:0}, {star_code:''},
    {author_uid:'100000000'}, {item_name:'雪地靴'}, {item_name:'菠萝×2'}, {expires_at:'2020-01-01'}]) {
    expect(buyableMissing({...listing,...extra}, missing, '100000000', Date.now())).toBe(false);
  }
});

it('uses displayed prices, numeric order and unknown last in either direction', () => {
  const items = [{id:1}, {id:2,price:'100',catalog_price:3}, {id:3,catalog_price:9}, {id:4,price:0}];
  expect(sortClientItems(items,'priceAsc').map(i=>i.id)).toEqual([4,3,2,1]);
  expect(sortClientItems(items,'priceDesc').map(i=>i.id)).toEqual([2,3,4,1]);
});

it('loads five pages per batch, deduplicates overlapping records and respects cancellation', async () => {
  const page = (n: number) => ({ windowKey:'day', stale:false, expiresAt:123,
    data:{ items:[{id:n},{id:n+1}], pagination:{page:n,limit:2,total:14} } } as AggregatorFetchResponse<AggregatorListData>);
  let last = page(1);
  const save = (reply: typeof last) => { last = reply; };
  await gatherListings(last, async n=>page(n), ()=>true, save);
  expect(last.data.items.length).toBe(6);
  expect(canExtend(last)).toBe(true);
  let active = true;
  await gatherListings(last, async n=>{ active=false; return page(n); }, ()=>active, save);
  expect(last.data.pagination.page).toBe(5);
  await gatherListings(last, async n=>page(n), ()=>true, save);
  expect(last.data.pagination.page).toBe(7);
  expect(canExtend(last)).toBe(false);
});

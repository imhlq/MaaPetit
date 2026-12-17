import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { assertFresh, dispatch, ledgerKey, makeRequests, phase, preview, quoteId } from '../src/components/aggregator/memoryPublish';
import { extractOwnerEntriesFromMutationResponse } from '../src/components/aggregator/aggregatorUtils';

const http = vi.hoisted(() => vi.fn());
vi.mock('@tauri-apps/plugin-http', () => ({fetch:http}));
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

const ore = {itemId:30136, name:'陨星矿石', quantity:2, unitPrice:20};
const consignment = {...capture, home:true, listings:[ore]};
const saleData = {consignment};
const period = '2026-12-12';
const catalog = {items:[{id:30136, name:ore.name, quantityMax:5, basePrice:20, stars:[], shiny:false, size:null}]};

it('requires a verified stand, detects changes and posts only supported fields to the aggregator', () => {
  const rows = preview(saleData).lines;
  expect(rows).toHaveLength(1);
  expect(makeRequests(rows,identity,'fixture')[0].request).toEqual({
    action:'create_consignment_items_batch',data:{items:[{...identity,itemName:'陨星矿石',itemCount:2}],authorClientToken:'fixture'},
  });
  for (const patch of [{home:false},{home:undefined},{listings:[]},{session:'switched'},
    ...[{quantity:1},{quantity:0},{unitPrice:19},{itemId:7}].map(v=>({listings:[{...ore,...v}]}))]) {
    expect(() => assertFresh(rows,preview({consignment:{...consignment,...patch}}).lines)).toThrow();
  }
  expect(preview({...saleData,shop,consignment:{...consignment,home:false}}).lines).toHaveLength(2);
});

function fakePid(post: (url:string, body:any)=>Response) {
  http.mockReset().mockImplementation(async (url:string, init:RequestInit) => {
    if (init.method === 'POST') return post(url,JSON.parse(String(init.body)));
    if (url.endsWith('manifest.json')) return Response.json({basePath:'/data/v/abcdef'});
    if (url.endsWith('consignment-catalog.json')) return Response.json(catalog);
    return Response.json({period:period+(url.endsWith('crops')?'-1':''),resetAt:'2026-12-12T20:00:00+08:00'});
  });
}

it('separates site receipts and sends no aggregator tokens to the second site',async () => {
  const rows = preview({market,shop:{...shop,itemIds:{街头邮箱:2342,藤编脏衣篓:2222}},consignment},Date.now(),'','both').lines;
  const bodies: Record<string,any> = {};
  fakePid((url,body) => {
    bodies[url] = body;
    if (body.period) return Response.json({listings:[{id:'1',period,profile:body.profile,entry:body.entries[0],editToken:'edit'}]});
    return Response.json({post:{...body,period:body.items ? period : period+'-1',id:'2'}});
  });
  const send = vi.fn().mockResolvedValue(success);
  const run = () => dispatch(rows,identity,'private-token',()=>true,send,vi.fn(),vi.fn());
  await run();
  expect(send).toHaveBeenCalledTimes(5);
  const base = 'https://xbgd.pid.im/api/market/';
  expect(bodies[base+'consignments']).toEqual({period, profile:{nick:'fixture',uid:'123456789',starCode:'AB12CD34'},
    entries:[{itemId:30136,quantityMin:2,quantityMax:2,priceMin:20,priceMax:20,stars:null,shiny:false,size:null}]});
  expect(bodies[base+'crops'].entries[0]).toEqual({cropId:30212,price:6});
  expect(bodies[base+'shop'].items[0]).toEqual({itemId:2342,inside:true});
  expect(JSON.stringify(bodies)).not.toContain('private-token');
  const calls = http.mock.calls.length;
  await run();
  expect(http).toHaveBeenCalledTimes(calls);
  expect(send).toHaveBeenCalledTimes(5);
  for(const row of rows) expect(phase(await ledgerKey(identity.starCode,row))).toBe('success');
});

it('does not post when stock changes and never replays an uncertain external write',async () => {
  const rows = preview(saleData,Date.now(),'','pid').lines;
  const post = vi.fn().mockReturnValue(Response.json({listings:[]}));
  fakePid(post);
  const run = (valid:boolean) => dispatch(rows,identity,'',()=>valid,vi.fn(),vi.fn(),vi.fn());
  await expect(run(false)).rejects.toThrow();
  expect(post).not.toHaveBeenCalled();
  await run(true); await run(true);
  expect(post).toHaveBeenCalledTimes(1);
  expect(phase(await ledgerKey(identity.starCode,rows[0]))).toBe('unknown');
});

it('does not submit unknown traits or override a price conflict',async () => {
  const rows = preview(saleData,Date.now(),'','pid').lines;
  const post = vi.fn().mockReturnValue(Response.json({error:{code:'REPLACE_CONFIRM'}},{status:409}));
  fakePid(post);
  const run = () => dispatch(rows,identity,'',()=>true,vi.fn(),vi.fn(),vi.fn());
  rows[0].itemId = 9;
  await expect(run()).rejects.toThrow('额外属性');
  expect(post).not.toHaveBeenCalled();
  rows[0].itemId = ore.itemId;
  await run();
  expect(post).toHaveBeenCalledTimes(1);
  expect(phase(await ledgerKey(identity.starCode,rows[0]))).toBe('failed');
});

import type { AggregatorIdentity, AggregatorMutateRequest, AggregatorMutateResponse } from '@/types/aggregator';
import { aggregatorWindowKey, normalizeStarCode, normalizeAggregatorMutation } from '@/services/aggregatorService';
import { captureWindow, marketSelection, shopSelection, type Publication, type Quote } from '@/services/petitMemory';
import { validateConsignmentInput, validateShopPublishInput, validateVegetableRows, vegetableRequests } from './aggregatorUtils';

import { pidPeriod, PidPreviewError, preparePid } from './pidMarket';

export type Endpoint = 'shop_items' | 'vegetable_prices' | 'consignment_items';
export type Destination = 'sanha' | 'pid' | 'both';
export type Line = {
  site?: "pid"; itemId?: number; quantity?: number;
  endpoint: Endpoint; window: string; session: string; name: string; price?: number;
};
export type Phase = 'pending' | 'sending' | 'success' | 'failed' | 'unknown';
export const labels: Record<Phase, string> = {
  pending: '待发布', sending: '提交中', success: '已发布', failed: '未发送或被拒绝', unknown: '待核实',
};
// Keep the existing shop and vegetable ledger keys intact.
export const lineId = (r: Line) => JSON.stringify([r.endpoint, r.window, r.name, r.price,
  ...(r.quantity ? [r.itemId, r.quantity] : []), ...(r.site ? [r.site, r.itemId] : [])]);
const currentWindow = (r: Line) => r.site ? pidPeriod(r.endpoint) :
  aggregatorWindowKey(r.endpoint === 'consignment_items' ? 'shop_items' : r.endpoint);
export const quoteId = (quotes: Quote[]) =>
  JSON.stringify(quotes.map(q => [q.cropName, q.price]).sort());

export function preview(data: Publication, now = Date.now(), expected = '', target: Destination = 'sanha') {
  const lines: Line[] = [], notes: string[] = [];
  const { market, shop, consignment } = data;
  try {
    if (!market?.session || market.home === false) throw Error();
    if (expected && quoteId(market.quotes) !== expected) throw Error();
    const { supported, unsupported } = marketSelection(market, now);
    for (const q of supported) lines.push({ endpoint: 'vegetable_prices', session: market.session,
      window: aggregatorWindowKey('vegetable_prices', now), name: q.cropName, price: q.price });
    for (const q of unsupported) notes.push(q.cropName + ' ' + q.price + ' · 平台价格范围未核实，已跳过');
  } catch { notes.push('未核实本人报价，请回到本星室外主画面后重新同步'); }
  try {
    if (!shop?.session || shop.home === false) throw Error();
    const { names, memoryWindow } = shopSelection(shop, now);
    for (const name of names.split('\n').filter(Boolean)) lines.push({
      endpoint: 'shop_items', session: shop.session, window: memoryWindow, name, itemId: shop.itemIds?.[name],
    });
    notes.push('店内陈列 · 无库存计数 ' + shop.uncounted + ' 件，已排除售罄或异常 ' + shop.skipped + ' 件');
  } catch { notes.push('未核实店内陈列，请回到本星后同步'); }
  try {
    if (!consignment?.session || consignment.home !== true) throw Error();
    const window = captureWindow(consignment, 'shop_items', now);
    const grouped = new Map<number, Line>();
    for (const {itemId, name, quantity, unitPrice} of consignment.listings) {
      if (![itemId,quantity,unitPrice,quantity*unitPrice].every(v => Number.isSafeInteger(v) && v > 0)
          || !name.trim() || Array.from(name).length > 15) throw Error();
      const old = grouped.get(itemId);
      if (old && (old.price !== unitPrice || old.name !== name)) throw Error();
      const count = quantity + (old?.quantity ?? 0);
      if (!Number.isSafeInteger(count*unitPrice)) throw Error();
      grouped.set(itemId, {endpoint:'consignment_items', session:consignment.session, window, name,
        itemId, quantity:count, price:unitPrice});
    }
    if (!grouped.size) notes.push('寄售架暂无在售物品');
    lines.push(...grouped.values());
  } catch { notes.push('未核实寄售库存，请在本星室外靠近寄售架后重新同步'); }
  if (new Set(lines.map(r => r.session)).size > 1) throw Error('session');
  const output = target === 'pid' ? [] : [...lines];
  if (target !== 'sanha') {
    for (const r of lines) {
      if (r.endpoint === 'shop_items' && (!Number.isSafeInteger(r.itemId) || !r.itemId)) {
        notes.push(r.name + ' · 未核实商品编号，星布谷星笺已跳过');
        continue;
      }
      const source = r.endpoint === 'shop_items' ? shop : r.endpoint === 'vegetable_prices' ? market : consignment;
      const window = pidPeriod(r.endpoint, now);
      if (!source || pidPeriod(r.endpoint, Date.parse(source.start)) !== window) continue;
      output.push({...r, site:'pid', window});
    }
  }
  return { lines: output, notes, verifiedHome: output.length > 0 && output.every(r =>
    (r.endpoint === 'shop_items' ? shop : r.endpoint === 'vegetable_prices' ? market : consignment)?.home === true) };
}

export async function ledgerKey(starCode: string, row: Line) {
  // A renamed profile or a missing optional UID must not bypass deduplication.
  const bytes = new TextEncoder().encode(JSON.stringify([normalizeStarCode(starCode), lineId(row)]));
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return 'maapetit.publish.v1.' + row.window + '.' + Array.from(hash, b => b.toString(16).padStart(2, '0')).join('');
}

export function phase(key: string): Phase {
  const state = localStorage.getItem(key);
  if (state === null) return 'pending';
  if (state === 'success' || state === 'failed') return state;
  return 'unknown'; // Includes an interrupted write, or an unreadable state.
}

export function makeRequests(rows: Line[], identity: AggregatorIdentity, token: string) {
  const jobs: { rows: Line[]; request: AggregatorMutateRequest }[] = [];
  if (rows.some(r => r.site)) throw Error('site');
  const sales = rows.filter(r => r.endpoint === 'consignment_items');
  if (sales.length) {
    const items = sales.map(r => ({itemName:r.name, itemCount:String(r.quantity)}));
    if (validateConsignmentInput({...identity, items})) throw Error('consignment');
    jobs.push({rows:sales, request:{action:'create_consignment_items_batch',
      data:{items:sales.map(r => ({...identity, itemName:r.name, itemCount:r.quantity})), authorClientToken:token}}});
  }
  const shop = rows.filter(r => r.endpoint === 'shop_items');
  if (shop.length) {
    const { error, itemNames } = validateShopPublishInput({ ...identity, rawItemNames: shop.map(r => r.name).join('\n') });
    if (error || itemNames.length !== shop.length) throw Error('shop');
    jobs.push({ rows: shop, request: { action: 'create_shop_items_batch',
      data: { ...identity, itemNames, authorClientToken: token } } });
  }
  for (const row of rows.filter(r => r.endpoint === 'vegetable_prices')) {
    const input = [{ starCode: identity.starCode, gameUid: identity.authorUid, authorName: identity.authorName,
      cropName: row.name, price: String(row.price), note: '' }];
    if (validateVegetableRows(input)) throw Error('market');
    jobs.push({ rows: [row], request: vegetableRequests(input, token)[0] });
  }
  jobs.forEach(job => normalizeAggregatorMutation(job.request));
  return jobs;
}

export function assertFresh(rows: Line[], current: Line[]) {
  if (!rows.length || new Set(rows.map(lineId)).size !== rows.length ||
    rows.some(r => !r.session || currentWindow(r) !== r.window ||
      !current.some(next => next.session === r.session && next.itemId === r.itemId && lineId(next) === lineId(r)))) throw Error('changed');
}

// Caller holds a Web Lock spanning revalidation, journal writes and dispatch.
export async function dispatch(
  rows: Line[], identity: AggregatorIdentity, token: string,
  guard: (batch: Line[]) => boolean | Promise<boolean>,
  send: (req: AggregatorMutateRequest, period: string) => Promise<AggregatorMutateResponse>,
  remember: (endpoint: Endpoint, response: AggregatorMutateResponse) => void,
  update: (key: string, state: Phase) => void,
) {
  const keys = new Map<Line, string>();
  for (const row of rows) keys.set(row, await ledgerKey(identity.starCode, row));
  const ready = rows.filter(r => ['pending', 'failed'].includes(phase(keys.get(r)!)));
  if (!ready.length) return;
  assertFresh(ready, rows);
  const jobs: {rows: Line[]; request?: AggregatorMutateRequest}[] =
    makeRequests(ready.filter(r => !r.site), identity, token);
  for (const endpoint of ['consignment_items','vegetable_prices','shop_items']) {
    const batch = ready.filter(r => r.site === 'pid' && r.endpoint === endpoint);
    // Shop posts add to prior stock; the site accepts at most 30 per request.
    const limit = endpoint === 'vegetable_prices' ? 60 : 30;
    for (let i=0; i<batch.length; i+=limit) jobs.push({rows:batch.slice(i,i+limit)});
  }
  for (const job of jobs) {
    const first = job.rows[0];
    const { endpoint, window } = first;
    const submit = job.request ? undefined : await preparePid(job.rows, identity).catch(error => {
      if (error instanceof PidPreviewError) throw error;
      throw new PidPreviewError('星布谷星笺暂时无法复核目录或时段，本组尚未发送。请检查网络或重新同步');
    });
    if (!(await guard(job.rows)) || window !== currentWindow(first)) throw Error('changed');
    const mark = (state: Phase) => {
      for (const row of job.rows) {
        const key = keys.get(row)!;
        localStorage.setItem(key, state);
        update(key, state);
      }
    };
    mark('sending');
    let result: AggregatorMutateResponse | undefined;
    try {
      if (job.request) result = await send(job.request, endpoint === 'consignment_items' ? '' : window);
      else if (submit) await submit();
      else throw Error('site');
    }
    catch (error) {
      const code = (error as { code?: string })?.code;
      const rejected = ['INVALID_REQUEST', 'MUTATION_REJECTED', 'WINDOW_RESET'].includes(code ?? '');
      mark(rejected ? 'failed' : 'unknown');
      if (!rejected || code === 'WINDOW_RESET') break;
      continue;
    }
    mark('success');
    if (result && window === currentWindow(first)) remember(endpoint, result);
  }
}

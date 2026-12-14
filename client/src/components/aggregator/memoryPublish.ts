import type { AggregatorIdentity, AggregatorMutateRequest, AggregatorMutateResponse } from '@/types/aggregator';
import { aggregatorWindowKey, normalizeStarCode, normalizeAggregatorMutation } from '@/services/aggregatorService';
import { marketSelection, shopSelection, type Publication, type Quote } from '@/services/petitMemory';
import { validateShopPublishInput, validateVegetableRows, vegetableRequests } from './aggregatorUtils';

type Endpoint = 'shop_items' | 'vegetable_prices';
export type Line = {
  endpoint: Endpoint; window: string; session: string; name: string; price?: number;
};
export type Phase = 'pending' | 'sending' | 'success' | 'failed' | 'unknown';
export const labels: Record<Phase, string> = {
  pending: '待发布', sending: '提交中', success: '已发布', failed: '未发送或被拒绝', unknown: '待核实',
};
export const lineId = (r: Line) => JSON.stringify([r.endpoint, r.window, r.name, r.price]);
export const quoteId = (quotes: Quote[]) =>
  JSON.stringify(quotes.map(q => [q.cropName, q.price]).sort());

export function preview(data: Publication, now = Date.now(), expected = '') {
  const lines: Line[] = [], notes: string[] = [];
  const { market, shop } = data;
  try {
    if (!market?.session || market.home === false) throw Error();
    if (expected && quoteId(market.quotes) !== expected) throw Error();
    const { supported, unsupported } = marketSelection(market, now);
    for (const q of supported) lines.push({ endpoint: 'vegetable_prices', session: market.session,
      window: aggregatorWindowKey('vegetable_prices', now), name: q.cropName, price: q.price });
    for (const q of unsupported) notes.push(q.cropName + ' ' + q.price + ' · 平台价格范围未核实，已跳过');
  } catch { notes.push('未核实本人报价，请在本星打开格连菜市的本人页后重新同步'); }
  try {
    if (!shop?.session || shop.home === false) throw Error();
    const { names, memoryWindow } = shopSelection(shop, now);
    for (const name of names.split('\n').filter(Boolean)) lines.push({
      endpoint: 'shop_items', session: shop.session, window: memoryWindow, name,
    });
    notes.push('店内陈列 · 无库存计数 ' + shop.uncounted + ' 件，已排除售罄或异常 ' + shop.skipped + ' 件');
  } catch { notes.push('未核实店内陈列，请回到本星后同步'); }
  if (new Set(lines.map(r => r.session)).size > 1) throw Error('session');
  return { lines, notes, verifiedHome: lines.length > 0 && lines.every(r =>
    (r.endpoint === 'shop_items' ? shop : market)?.home === true) };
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
    rows.some(r => !r.session || aggregatorWindowKey(r.endpoint) !== r.window ||
      !current.some(next => next.session === r.session && lineId(next) === lineId(r)))) throw Error('changed');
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
  for (const job of makeRequests(ready, identity, token)) {
    const { endpoint, window } = job.rows[0];
    if (!(await guard(job.rows)) || window !== aggregatorWindowKey(endpoint)) throw Error('changed');
    const mark = (state: Phase) => {
      for (const row of job.rows) {
        const key = keys.get(row)!;
        localStorage.setItem(key, state);
        update(key, state);
      }
    };
    mark('sending');
    let result: AggregatorMutateResponse;
    try { result = await send(job.request, window); }
    catch (error) {
      const code = (error as { code?: string })?.code;
      const rejected = ['INVALID_REQUEST', 'MUTATION_REJECTED', 'WINDOW_RESET'].includes(code ?? '');
      mark(rejected ? 'failed' : 'unknown');
      if (!rejected || code === 'WINDOW_RESET') break;
      continue;
    }
    mark('success');
    if (window === aggregatorWindowKey(endpoint)) remember(endpoint, result);
  }
}

import { fetch as http } from '@tauri-apps/plugin-http';
import type { AggregatorIdentity } from '@/types/aggregator';
import { aggregatorWindowKey, normalizeStarCode } from '@/services/aggregatorService';
import { validateIdentityInput } from './aggregatorUtils';
import type { Endpoint, Line } from './memoryPublish';

const origin = 'https://xbgd.pid.im';
const paths = { vegetable_prices: 'crops', shop_items: 'shop', consignment_items: 'consignments' };
// The crop market indexes seeds. Harvested item IDs are different.
const seeds = new Map(Object.entries({
  小麦:30212, 番茄:30213, 百香果:30259, 甜瓜:120006, 水稻:120025, 土豆:120038, 菠萝:120052,
  卷心菜:120066, 辣椒:120080, 玉米:120094, 草莓:120108, 黄瓜:120122, 胡萝卜:120136, 茄子:120150,
}));

export function pidPeriod(endpoint: Endpoint, now = Date.now()) {
  const day = aggregatorWindowKey('shop_items', now);
  const hour = new Date(now + 8 * 3600000).getUTCHours();
  return endpoint === 'vegetable_prices' ? day + '-' + (hour < 6 || hour >= 20 ? 2 : hour < 12 ? 0 : 1) : day;
}

async function request(path: string, body?: object) {
  const response = await http(origin + path, {
    method: body ? 'POST' : 'GET', maxRedirections: 0, connectTimeout: 8000,
    signal: AbortSignal.timeout(18000), credentials:'omit',
    ...(body && {headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}),
  });
  if (!response.ok) {
    if (body && [400,401,403,409,422,429].includes(response.status))
      throw Object.assign(Error('rejected'), {code:'MUTATION_REJECTED'});
    throw Error('pid');
  }
  return response.json();
}

type Product = {id:number; name:string; basePrice:number; quantityMax:number;
  stars:number[]; size:unknown; shiny:boolean; category:string};

export class PidPreviewError extends Error {}

async function consignments(rows: Line[]) {
  const {basePath} = await request('/data/manifest.json');
  if (typeof basePath !== 'string' || !/^\/data\/v\/[a-f0-9]+$/.test(basePath)) throw Error('catalog');
  const {items}: {items:Product[]} = await request(basePath + '/consignment-catalog.json');
  return rows.map(({itemId,name,quantity,price}) => {
    const item = items.find(v => v.id === itemId && v.name === name);
    if (!item || item.size || item.shiny || item.stars.length || ['创想卡','新春福袋用'].includes(item.category))
      throw new PidPreviewError(name + ' · 星笺目录未收录或需要额外属性，请取消勾选该项后重试');
    if (!quantity || !price || quantity > item.quantityMax || !Number.isFinite(item.basePrice)
        || price < Math.ceil(item.basePrice/2) || price > Math.floor(item.basePrice*1.5))
      throw new PidPreviewError(name + ' · 数量或价格超出星笺允许范围');
    return {itemId, quantityMin:quantity, quantityMax:quantity, priceMin:price, priceMax:price,
      stars:null, size:null, shiny:false};
  });
}

// Resolve public metadata before the final local inventory check. No profile is sent until submit.
export async function preparePid(rows: Line[], identity: AggregatorIdentity) {
  const {endpoint, window:period} = rows[0];
  if (validateIdentityInput({...identity, requireStarCode:true}) || period !== pidPeriod(endpoint) ||
      rows.some(r => r.site !== 'pid' || r.endpoint !== endpoint || r.window !== period)) throw Error('pid');
  const profile = {nick:identity.authorName.trim(), starCode:normalizeStarCode(identity.starCode), uid:identity.authorUid.trim()};
  const path = '/api/market/' + paths[endpoint];
  const sale = endpoint === 'consignment_items';
  const shop = endpoint === 'shop_items';
  const entries = sale ? await consignments(rows) : shop ? rows.map(r => {
    if (!r.itemId || r.itemId <= 0 || !Number.isSafeInteger(r.itemId)) throw Error('item');
    return {itemId:r.itemId, inside:true};
  }) : rows.map(r => {
    const cropId = seeds.get(r.name);
    if (!cropId || !r.price) throw Error('crop');
    return {cropId, price:r.price};
  });
  const status = await request(path + (sale ? '?view=index&preview=1' : shop ? '?view=page&page=1' : ''));
  if (status.period !== period || !(Date.parse(status.resetAt) > Date.now()))
    throw new PidPreviewError('星笺已换期或本地时间不一致，请重新同步');
  const payload = sale ? {period, profile, entries} : shop ? {profile, items:entries} : {profile, entries};
  return async () => {
    if (period !== pidPeriod(endpoint) || Date.now() >= Date.parse(status.resetAt))
      throw Object.assign(Error('period'), {code:'WINDOW_RESET'});
    const result = await request(path, payload);
    const posts = sale ? result.listings : [result.post];
    if (!Array.isArray(posts) || posts.length !== (sale ? rows.length : 1)) throw Error('receipt');
    for (const post of posts) {
      if (!post?.id || post.period !== period || post.profile?.starCode?.toUpperCase() !== profile.starCode ||
          (profile.uid && post.profile.uid !== profile.uid)) throw Error('receipt');
      if (sale && typeof post.editToken === 'string' && post.editToken)
        localStorage.setItem('maapetit.pid.consignment.' + period + '.' + post.id, post.editToken);
    }
    const actual: Record<string,unknown>[] = sale ? posts.map(p => p.entry)
      : shop ? result.post.items : result.post.entries;
    if (!entries.every(entry => actual.some(a => Object.entries(entry).every(([k,v]) => a[k] === v))))
      throw Error('receipt');
  };
}

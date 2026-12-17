import { invoke } from '@tauri-apps/api/core';
import { aggregatorWindowKey, CROP_PRICE_RANGES, isValidCropPrice } from './aggregatorService';

export type Entry = { sub: number; id: number; name: string };
export type Capture = { session: string; home?: boolean; start: string; end: string };
export type Publication = {
  market?: Market & Capture; shop?: IndoorShop & Capture;
  consignment?: Capture & { listings: { itemId: number; name: string; quantity: number; unitPrice: number }[] };
  errors?: Record<string, string>;
};
export const readPublication = () => invoke<Publication>('read_petit_memory', { section: 'publication' });
export type Quote = { cropName: string; price: number };
export type Market = { start: string; end: string; quotes: Quote[] };

export type Member = Entry & { unlocked: boolean | null };
export type Collection = { verifiedUid?: string; members: Member[]; goods?: Member[]; captured: string; catalog: string };
export const readCodex = () => invoke<Collection>('read_petit_memory', { section: 'codex' });
export type Ingredients = Record<number, number>;
export const readCooking = () =>
  invoke<Collection & { ingredients: Ingredients; bookUnavailable?: boolean }>('read_petit_memory', { section: 'cooking' });
export const readMarket = () => invoke<Market & Capture>('read_petit_memory', { section: 'market' });

export type IndoorShop = {
  start: string; end: string; names: string[]; itemIds?: Record<string, number>; skipped: number; uncounted: number;
};
export const readIndoorShop = () => invoke<IndoorShop & Capture>('read_petit_memory', { section: 'shop' });

export function captureWindow(market: { start: string; end: string }, endpoint: 'shop_items' | 'vegetable_prices', now: number) {
  const start = Date.parse(market.start);
  const end = Date.parse(market.end);
  if (!(start <= end && end <= now && now - start <= 120000)
      || aggregatorWindowKey(endpoint, start) !== aggregatorWindowKey(endpoint, now)) {
    throw new Error('stale capture');
  }
  return aggregatorWindowKey(endpoint, start);
}

export function shopSelection(shop: IndoorShop, now = Date.now()) {
  const memoryWindow = captureWindow(shop, 'shop_items', now);
  if (shop.names.length > 50 || shop.names.some(n => typeof n !== 'string' || !n.trim()
    || /[\r\n,，]/.test(n) || Array.from(n).length > 15)) throw new Error('invalid shop names');
  return { names: [...new Set(shop.names)].join('\n'), memoryWindow };
}

export function marketSelection(market: Market, now = Date.now()) {
  captureWindow(market, 'vegetable_prices', now);
  if (market.quotes.length !== 3 || new Set(market.quotes.map(q => q.cropName)).size !== 3
      || market.quotes.some(q => q.cropName === '百香果' ? !Number.isSafeInteger(q.price) || q.price <= 0 : !Object.prototype.hasOwnProperty.call(CROP_PRICE_RANGES, q.cropName)
        || !Number.isInteger(q.price) || !isValidCropPrice(q.cropName, q.price))) {
    throw new Error('invalid quotes');
  }
  return {
    supported: market.quotes.filter(q => q.cropName !== '百香果'),
    unsupported: market.quotes.filter(q => q.cropName === '百香果'),
  };
}

export function currentQuotes(market: Market, now = Date.now()) {
  return marketSelection(market, now).supported;
}

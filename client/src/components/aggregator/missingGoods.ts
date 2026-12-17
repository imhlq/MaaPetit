import type { Collection } from '@/services/petitMemory';
import type { AggregatorItem } from '@/types/aggregator';
import { isValidGameUid, isValidStarCode } from '@/services/aggregatorService';
import { getItemAuthorUid, getItemStarCode } from './aggregatorUtils';

const key = (name: string) => name.normalize('NFKC').trim().toLowerCase();

export function missingGoods(book: Collection | null) {
  const missing = new Set<string>(), ambiguous = new Set<string>();
  for (const entry of [...(book?.members ?? []), ...(book?.goods ?? [])]) {
    const name = key(entry.name);
    if (!name || entry.unlocked !== false || missing.has(name)) ambiguous.add(name);
    else missing.add(name);
  }
  // Listings identify goods by display name. Don't guess a variant.
  for (const name of ambiguous) missing.delete(name);
  return missing;
}

export function buyableMissing(item: AggregatorItem, missing: ReadonlySet<string>, uid: string, now: number) {
  if (typeof item.item_name !== 'string' || !missing.has(key(item.item_name))) return false;
  const author = getItemAuthorUid(item);
  if (!isValidStarCode(getItemStarCode(item).toUpperCase()) && !(author && isValidGameUid(author))) return false;
  if (uid && uid === author) return false;
  if (item.closed_at || item.sold_out || item.is_sold_out || item.available === false || item.is_active === false ||
      ['closed','fulfilled','sold_out','sold','completed','expired','deleted','inactive'].includes(String(item.status).toLowerCase())) return false;
  if (typeof item.expires_at === 'string' && Date.parse(item.expires_at) <= now) return false;
  return [item.item_count, item.remaining, item.stock].every(n => n == null || Number(n) > 0);
}

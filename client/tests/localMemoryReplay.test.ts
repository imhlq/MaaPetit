import { readFileSync, existsSync } from 'node:fs';
import { it, expect } from 'vitest';
import type { Entry } from '../src/services/petitMemory';
import { creatures } from '../src/utils/handbookCreatures';
import { CUISINE_RECIPES } from '../src/utils/cuisineRecipes';
import { CROP_CATALOG } from '../src/utils/cropPlantingData';
import { flowerTargets, getFlowerDetails } from '../src/utils/handbookFlowers';
import { shopSelection, currentQuotes, type Market, type IndoorShop } from '../src/services/petitMemory';
import { normalizeAggregatorMutation } from '../src/services/aggregatorService';
import { validateShopPublishInput, validateVegetableRows, vegetableRequests } from '../src/components/aggregator/aggregatorUtils';

// Optional local replay. Never include personal progress in the public test fixtures.
const file = '../.build/codex-validation.json';
it.skipIf(!existsSync(file))('matches every captured unlock against a handbook item', () => {
  const entries: Entry[] = JSON.parse(readFileSync(file, 'utf8')).entries;
  const creatureIds = new Set(creatures.map(c => Number(c.id)));
  const fruits = new Set(CROP_CATALOG.flatMap(c => c.fruits.map(f => f.id)));
  const flowers = new Set([...flowerTargets.values()].map(t => getFlowerDetails(t.family, t.color)?.itemId));
  const dishes = new Set(CUISINE_RECIPES.map(r => r.id));
  expect(entries.length).toBeGreaterThan(0);
  expect(entries.filter(e => {
    switch (e.sub) {
      case 101: case 102: case 103: return !creatureIds.has(e.id);
      case 301: return !fruits.has(e.id);
      case 302: return !flowers.has(e.id);
      case 401: return !dishes.has(e.name);
      default: return true;
    }
  })).toEqual([]);
});

const marketFile = '../.build/market-validation.json';
it.skipIf(!existsSync(marketFile))('prepares captured prices using a test identity without posting', () => {
  const market: Market = JSON.parse(readFileSync(marketFile, 'utf8'));
  const rows = currentQuotes(market, Date.parse(market.end)).map(q => ({
    starCode: 'AB12CD34', gameUid: '123456789', authorName: 'fixture', note: '',
    cropName: q.cropName, price: String(q.price),
  }));
  expect(validateVegetableRows(rows)).toBeNull();
  const requests = vegetableRequests(rows, 'fixture-client').map(r => normalizeAggregatorMutation(r));
  expect(requests.map(r => r.body)).toMatchObject(market.quotes.map(q => ({
    additionalData: { ...q, unit: '碎钱' },
  })));
});

const shopFile = '../.build/shop-validation.json';
it.skipIf(!existsSync(shopFile))('validates one batch of indoor products without posting', () => {
  const shop: IndoorShop = JSON.parse(readFileSync(shopFile, 'utf8'));
  const identity = { starCode: 'AB12CD34', authorUid: '123456789', authorName: 'fixture' };
  const { names } = shopSelection(shop, Date.parse(shop.end));
  const { error, itemNames } = validateShopPublishInput({ ...identity, rawItemNames: names });
  expect(error).toBeNull();
  const request = normalizeAggregatorMutation({
    action: 'create_shop_items_batch', data: { ...identity, itemNames, authorClientToken: 'fixture-token' },
  });
  expect(request.path).toBe('/shop/shop/items/batch');
  expect(request.method).toBe('POST');
  expect(request.body.itemNames).toEqual(shop.names);
  expect(request.body).not.toHaveProperty('memoryWindow');
});

const cookingFile = '../.build/cooking-replay.json';
it.skipIf(!existsSync(cookingFile))('ranks captured ingredients against the locked dishes', async () => {
  const { recommendCooking } = await import('../src/utils/cookingRecommendations');
  const [locked, counts]: [string[], Record<number, number>] = JSON.parse(readFileSync(cookingFile, 'utf8'));
  const rows = recommendCooking(new Set(locked), counts);
  expect(rows.every((row, i) => locked.includes(row.recipe.id) && (!i || row.servings <= rows[i-1].servings))).toBe(true);
  console.info('Cooking replay: ranked / positive servings', rows.length, rows.filter(row => row.servings > 0).length);
});

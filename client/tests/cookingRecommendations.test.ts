import { it, expect } from 'vitest';
import { maxServings, recommendCooking, inventoryRecipes, defaultCookingFilters, filterCooking } from '../src/utils/cookingRecommendations';
import { cookingDetails, recipeUsesItem } from '../src/utils/handbookCooking';
import { getSlotCandidateMaterials, getSlotPricingMaterials } from '../src/utils/materialPrices';
import { CUISINE_RECIPES, findCraftableRecipes } from '../src/utils/cuisineRecipes';

it('counts shared, overlapping and constrained ingredients without double spending', () => {
  expect(maxServings([], {})).toBe(0);
  expect(maxServings([[1], [1]], {1: 1})).toBe(0);
  expect(maxServings([[1], [1]], {1: 7})).toBe(3);
  expect(maxServings([[1, 2], [1]], {1: 4, 2: 4})).toBe(4);
  expect(maxServings([[1, 2], [2, 3], [1, 3], [4]], {1: 2, 2: 2, 3: 1, 4: 100})).toBe(1);
  expect(maxServings([[1], [2]], {1: 100})).toBe(0);
});

it('uses confirmed locks only and sorts independent estimates by servings', () => {
  const recipes = CUISINE_RECIPES.filter(r => r.ingredients.length && cookingDetails[r.name]);
  const counts = Object.fromEntries(recipes.flatMap(r => cookingDetails[r.name].slotItems.flat()).map(id => [id, 5]));
  const locked = new Set(recipes.slice(1).map(r => r.id));
  const rows = recommendCooking(locked, counts);
  expect(rows).toHaveLength(locked.size);
  expect(rows.every(row => locked.has(row.recipe.id))).toBe(true);
  expect(rows[0].servings).toBeGreaterThan(rows.at(-1)!.servings);
  expect(rows.every((row, i) => !i || row.servings <= rows[i-1].servings)).toBe(true);
  expect(recommendCooking(locked, {})).toEqual([]);
});

it('excludes 青衣鱼 from every mixed drink without removing it from cooking pots', () => {
  const drinks = CUISINE_RECIPES.filter(r => r.category === 'free' && r.appliance === 'juicer');
  const locked = new Set(drinks.map(r => r.id));
  expect(drinks).toHaveLength(3);
  expect(recommendCooking(locked, {41253: 99})).toEqual([]);
  expect(findCraftableRecipes(['sea_fish'], 'ignore', 'default', 'juicer').craftable).toEqual([]);
  for (const recipe of drinks) {
    expect(recipeUsesItem(recipe, '41253')).toBe(false);
    for (const slot of recipe.ingredients) {
      for (const materials of [getSlotCandidateMaterials(slot), getSlotPricingMaterials(slot)]) {
        expect(materials.length).toBeGreaterThan(0);
        expect(materials.some(m => m.category === 'aquatic' || m.category === 'coastal')).toBe(false);
      }
    }
  }
  const counts = {120153: 2, 52028: 6, 30218: 1};
  const rows = recommendCooking(locked, counts);
  expect(recommendCooking(locked, {...counts, 41253: 99})).toEqual(rows);
  expect(rows.map(r => [r.recipe.id, r.servings])).toEqual([
    ['家常什锦饮', 4], ['珍稀什锦饮', 2], ['梦幻什锦饮', 1],
  ]);
  expect(recommendCooking(new Set(['梦幻什锦砂锅']), {41253: 6})[0].servings).toBe(3);
});

it('keeps daily cooking independent of unlock progress and separates shortages', () => {
  const rows = inventoryRecipes({30161: 1});
  const book = { locked: new Set(['绚烂果汁']), unlocked: new Set(['和煦花果茶']) };
  const { ready, missing } = filterCooking(rows, book, defaultCookingFilters);
  expect(ready).toEqual([]);
  const juice = missing.find(r => r.recipe.name === '绚烂果汁')!;
  expect(juice.plan.filter(id => id === 30161)).toHaveLength(1);
  expect(juice.plan).toContain(null);
  expect(juice.price).toBeNull();
  const stock = inventoryRecipes({30161: 8, 52028: 2});
  const normal = filterCooking(stock, book, defaultCookingFilters);
  expect(normal.ready.some(row => !book.locked.has(row.recipe.id) && !book.unlocked.has(row.recipe.id))).toBe(true);
  expect(filterCooking(stock, book, {...defaultCookingFilters, unlock: 'unlocked'}).ready.map(r => r.recipe.id))
    .toEqual(['和煦花果茶']);
  expect(filterCooking(stock, book, {...defaultCookingFilters, unlock: 'locked'}).ready.map(r => r.recipe.id))
    .toEqual(['绚烂果汁']);
  expect(filterCooking(stock, book, {...defaultCookingFilters, appliance: 'oven', unlock: 'locked'}).ready).toEqual([]);
});

it('applies actual stock quality before counting and finds the cheapest feasible single serving', () => {
  const counts = {30161: 1, 30218: 10, 120153: 3};
  const mixed = (quality: 'normal_only' | 'up_to_purple' | 'ignore') =>
    inventoryRecipes(counts, quality).find(row => row.recipe.id === '家常什锦饮')!;
  expect(mixed('normal_only').servings).toBe(0);
  expect(mixed('up_to_purple').servings).toBe(2);
  expect(mixed('ignore').servings).toBe(7);
  expect(mixed('ignore').plan.filter(id => id === 30161).length).toBeLessThanOrEqual(1);
  expect(inventoryRecipes(counts, 'normal_only').some(r => r.recipe.id === '梦幻什锦饮')).toBe(false);
});

it('orders results by stock, stamina, actual material price and efficiency, and supports ingredient search', () => {
  const counts = Object.fromEntries(CUISINE_RECIPES.flatMap(r => cookingDetails[r.name]?.slotItems.flat() ?? [])
    .map(id => [id, 3]));
  const rows = inventoryRecipes(counts);
  const book = { unlocked: new Set<string>(), locked: new Set<string>() };
  const keys = { servings: 'servings', price_desc: 'price', efficiency_desc: 'efficiency', stamina_desc: 'stamina' } as const;
  for (const sort of Object.keys(keys) as (keyof typeof keys)[]) {
    const { ready } = filterCooking(rows, book, { ...defaultCookingFilters, sort });
    const field = keys[sort];
    const values = ready.map(r => (field === 'stamina' ? r.recipe.stamina : r[field]) ?? -1);
    expect(values.length).toBeGreaterThan(100);
    expect(values).toEqual([...values].sort((a,b) => b-a));
  }
  const fish = filterCooking(rows, book, {...defaultCookingFilters, query: '青衣鱼'});
  expect(fish.ready.length).toBeGreaterThan(0);
  expect(fish.ready.every(r => r.recipe.appliance !== 'juicer')).toBe(true);
  for (const row of rows) {
    expect(row.plan.filter(id => id === null)).toHaveLength(row.servings ? 0 : 1);
    row.plan.forEach((id, i) => {
      if (id !== null) {
        expect(row.slots[i]).toContain(id);
        expect(row.plan.filter(key => key === id).length).toBeLessThanOrEqual(counts[id]);
      }
    });
  }
});

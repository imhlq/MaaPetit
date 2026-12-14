import type { Ingredients } from '@/services/petitMemory';
import { CUISINE_RECIPES, filterRecipes, matchesQualityMode, type CuisineRecipe, type RecipeSortMode, type PantryQualityMode } from './cuisineRecipes';
import { cookingDetails, cookingItems } from './handbookCooking';
import { getMaterialById, getMaterialCookingCost, getSlotCandidateMaterials } from './materialPrices';

// A recipe has at most four slots. By Hall's matching condition, every subset
// of k slots needs k distinct units per serving from the union of its choices.
// The tightest subset gives the exact maximum, even for overlapping categories.
export function maxServings(slots: readonly number[][], counts: Ingredients) {
  if (!slots.length) return 0;
  let limit = Infinity;
  for (let mask = 1; mask < 1 << slots.length; mask++) {
    const choices = new Set<number>();
    let required = 0;
    slots.forEach((ids, index) => {
      if (!(mask & (1 << index))) return;
      required++;
      for (const id of ids) choices.add(id);
    });
    let available = 0;
    for (const id of choices) available += counts[id] ?? 0;
    limit = Math.min(limit, Math.floor(available / required));
    if (!limit) break;
  }
  return limit;
}

export type CookingFilters = {
  query: string;
  unlock: 'all' | 'unlocked' | 'locked';
  appliance: CuisineRecipe['appliance'] | 'all';
  category: CuisineRecipe['category'] | 'all';
  buffFamily: CuisineRecipe['buffFamily'] | 'all';
  quality: PantryQualityMode;
  sort: RecipeSortMode | 'servings';
  showMissing: boolean;
};

export const defaultCookingFilters: CookingFilters = {
  query: '', unlock: 'all', appliance: 'all', category: 'all', buffFamily: 'all',
  quality: 'ignore', sort: 'servings', showMissing: false,
};

function unitPrice(id: number) {
  const material = getMaterialById(id);
  return material ? getMaterialCookingCost(material) : cookingItems[id]?.price ?? Infinity;
}

export function ingredientName(id: number, english = false) {
  const item = cookingItems[id];
  return (english && item?.enName) || item?.name || getMaterialById(id)?.name || String(id);
}

function recipeSlots(recipe: CuisineRecipe) {
  const detail = cookingDetails[recipe.name];
  if (!detail) return recipe.ingredients.map(slot => getSlotCandidateMaterials(slot).map(item => item.id));
  const lists = detail.slotItems.map(ids => ids.map(Number));
  // The handbook lists the purple ingredient second in these two recipes.
  // Match the workbench order so the missing ingredient label is accurate.
  if (recipe.name === '甜瓜珍色花茶' || recipe.name === '珍蔬麦饮') {
    [lists[1], lists[2]] = [lists[2], lists[1]];
  }
  return lists;
}

const fixedRecipes = CUISINE_RECIPES.filter(r => r.ingredients.length > 0)
  .map(recipe => ({ recipe, choices: recipeSlots(recipe) }));

// For one serving each of the other slots can exhaust at most one cheaper
// choice. Trying the first N per slot suffices for an N-slot recipe.
function portion(slots: number[][], counts: Ingredients, short: boolean) {
  const order = slots.map((_, i) => i).sort((a, b) => slots[a].length - slots[b].length);
  const plan: (number | null)[] = slots.map(() => null);
  let best: (number | null)[] | undefined;
  let price = Infinity;
  function visit(pos: number, cost: number, canSkip: boolean) {
    if (cost >= price) return;
    if (pos === order.length) {
      best = plan.slice();
      price = cost;
      return;
    }
    const i = order[pos];
    for (const id of slots[i].slice(0, slots.length)) {
      if (plan.filter(value => value === id).length >= counts[id]) continue;
      plan[i] = id;
      visit(pos + 1, cost + unitPrice(id), canSkip);
      plan[i] = null;
    }
    if (canSkip) visit(pos + 1, cost, false);
  }
  visit(0, 0, short);
  return best ? { plan: best, price: short ? null : price } : null;
}

export function inventoryRecipes(counts: Ingredients, quality: PantryQualityMode = 'ignore') {
  const limit = quality === 'normal_only' ? 1 : quality === 'up_to_purple' ? 2 : 3;
  const available = new Set(Object.keys(counts).map(Number).filter(id =>
    counts[id] > 0 && (cookingItems[id]?.quality ?? getMaterialById(id)?.quality ?? Infinity) <= limit));
  return fixedRecipes.flatMap(({ recipe, choices }) => {
    if (!matchesQualityMode(recipe, quality)) return [];
    const slots = choices.map(ids => ids.filter(id => available.has(id))
      .sort((a, b) => unitPrice(a) - unitPrice(b) || counts[b] - counts[a]));
    if (slots.filter(slot => !slot.length).length > 1) return [];
    const servings = maxServings(slots, counts);
    const sample = portion(slots, counts, servings === 0);
    if (!sample) return [];
    const efficiency = sample.price && recipe.stamina != null ? recipe.stamina / sample.price : null;
    return [{ recipe, slots, servings, ...sample, efficiency }];
  });
}

export type CookingRow = ReturnType<typeof inventoryRecipes>[number];

export function filterCooking(rows: CookingRow[], book: { locked: ReadonlySet<string>; unlocked: ReadonlySet<string> },
  filters: CookingFilters) {
  const { query, category, appliance, buffFamily, unlock, sort } = filters;
  const allowed = new Set(filterRecipes({ category, appliance, buffFamily }).map(r => r.id));
  const key = query.trim().toLowerCase();
  const matches = key ? new Set(filterRecipes({ query: key }).map(r => r.id)) : null;
  const list = rows.filter(({ recipe, slots }) =>
    allowed.has(recipe.id) && (unlock === 'all' || book[unlock].has(recipe.id)) &&
    (!matches || matches.has(recipe.id) || slots.some(ids => ids.some(id =>
      ingredientName(id).includes(key) || ingredientName(id, true).toLowerCase().includes(key)))));
  const value = (row: CookingRow) => {
    switch (sort) {
      case 'efficiency_desc': return row.efficiency ?? -1;
      case 'stamina_desc': return row.recipe.stamina ?? -1;
      case 'price_desc': return row.price ?? -1;
      case 'servings': return row.servings;
      default: return 0;
    }
  };
  if (sort !== 'default') list.sort((a, b) => value(b) - value(a) || b.servings - a.servings);
  return { ready: list.filter(row => row.servings > 0), missing: list.filter(row => !row.servings) };
}

export function recommendCooking(locked: ReadonlySet<string>, counts: Ingredients) {
  return inventoryRecipes(counts).filter(row => locked.has(row.recipe.id) && row.slots.every(slot => slot.length))
    .sort((a, b) => b.servings - a.servings);
}

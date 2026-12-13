import { expect, it } from 'vitest';
import { toggleActivity, selection, executeFlow, progress, type Survey } from '../src/components/navigation/islandFlow';

function snapshot(n: number): Survey {
  return { points: [], total: 87, done: n, skipped: 0, missingTrees: false,
    pos: [0, 0], reason: null, ticket: n === 87 ? null : String(n + 1) };
}

it('only submits enabled choices in canonical order', () => {
  expect(selection(['chop', 'fish', 'pickup', 'chop'])).toBe('pickup,chop');
  expect(selection(['water'])).toBe('water');
  expect(toggleActivity(['chop','pickup'], 'water')).toEqual(['water']);
  expect(toggleActivity(['water'], 'chop')).toEqual(['chop']);
  expect(toggleActivity(['water'], 'pickup')).toEqual(['pickup']);
  expect(() => selection(['water','pickup'])).toThrow('独立');
});

it('watering requires per-run consent for food and counts flowers', async () => {
  const calls: string[] = [];
  for (const food of [true, false]) {
    await executeFlow(['water'], async (_, ticket) => {
      calls.push(ticket);
      return snapshot(87);
    }, () => {}, () => false, food);
  }
  expect(calls).toEqual(['water+food','water']);
  expect(progress({...snapshot(6),beds:2})).toContain('已浇 6 / 87 株');
});

it('runs all points with a new ticket per stop', async () => {
  const calls: string[] = [];
  const counts: number[] = [];
  await executeFlow(['chop', 'pickup'], async (action, ticket) => {
    calls.push(action + '/' + ticket);
    return snapshot(calls.length - 1);
  }, s => counts.push(s.done), () => false);
  expect(calls[0]).toBe('begin/pickup,chop');
  expect(calls.at(-1)).toBe('step/87');
  expect(counts).toEqual(Array.from({ length: 88 }, (_, n) => n));
});

it('stops before asking for another target', async () => {
  let count = 0;
  await executeFlow(['pickup'], async () => snapshot(count++), () => {}, () => count === 3);
  expect(count).toBe(3);
  expect(progress({ ...snapshot(3), ticket: null, reason: 'hit_unconfirmed' })).toContain('未确认命中');
});

it('opts into food only for the selected chopping run', async () => {
  const calls: string[] = [];
  const request = async (_action: string, ticket: string) => {
    calls.push(ticket);
    return snapshot(87);
  };
  await executeFlow(['chop', 'pickup'], request, () => {}, () => false, true);
  await executeFlow(['pickup'], request, () => {}, () => false, true);
  await executeFlow(['chop'], request, () => {}, () => false);
  expect(calls).toEqual(['pickup,chop+food', 'pickup', 'chop']);
});

it('keeps irrigation separate and scopes the shortcut to one run', async () => {
  expect(toggleActivity(['water'], 'farm')).toEqual(['farm']);
  expect(toggleActivity(['farm'], 'water')).toEqual(['water']);
  expect(toggleActivity(['farm'], 'pickup')).toEqual(['pickup']);
  expect(() => selection(['farm','water'])).toThrow('独立');
  const tickets: string[] = [];
  for (const food of [true, false]) {
    await executeFlow(['farm'], async (_, ticket) => {
      tickets.push(ticket);
      return snapshot(87);
    }, () => {}, () => false, food);
  }
  expect(tickets).toEqual(['farm+food','farm']);
  expect(progress({...snapshot(4), watering:'farm'})).toContain('已浇 4 / 87 格');
});

it('reports only confirmed friend watering as help', () => {
  const s = { ...snapshot(6), beds: 3, watering: 'water' as const };
  expect(progress(s)).not.toContain('好友');
  expect(progress({...s, assisting:true})).toContain('已帮好友浇花 6 / 87 株');
});

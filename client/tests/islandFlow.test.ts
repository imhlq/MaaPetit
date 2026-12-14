import { expect, it } from 'vitest';
import { usesFood, toggleActivity, selection, executeFlow, progress, type Survey } from '../src/components/navigation/islandFlow';

function snapshot(n: number): Survey {
  return { points: [], total: 87, done: n, skipped: 0, missingTrees: false,
    pos: [0, 0], reason: null, ticket: n === 87 ? null : String(n + 1) };
}

it('only submits enabled choices in canonical order', () => {
  expect(selection(['chop', 'pickup', 'chop'])).toBe('pickup,chop');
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

it('runs net tracking alone, requests food only by consent and reports actual catches', async () => {
  expect(toggleActivity(['pickup','chop'], 'insect')).toEqual(['insect']);
  expect(toggleActivity(['insect'], 'pickup')).toEqual(['pickup']);
  expect(toggleActivity(['insect'], 'water')).toEqual(['water']);
  expect(() => selection(['insect','chop'])).toThrow('独立');
  const calls: string[] = [];
  for (const consent of [false,true]) {
    await executeFlow(['insect'], async (action,ticket) => {
      calls.push(ticket);
      return {...snapshot(1), ticket: action === 'begin' ? 'token' : null};
    }, () => {}, () => false, consent);
  }
  expect(calls).toEqual(['insect','token','insect+food','token']);
  expect(progress({...snapshot(2),net:{last:'虎斑蝶',meals:1,seconds:12}})).toContain('捕获 2 只');
});

it('keeps flying star catches independent from insects and other tasks', async () => {
  expect(toggleActivity(['pickup','chop'], 'star')).toEqual(['star']);
  expect(toggleActivity(['star'], 'insect')).toEqual(['insect']);
  expect(toggleActivity(['insect'], 'star')).toEqual(['star']);
  expect(() => selection(['insect','star'])).toThrow('独立');
  const calls: string[] = [];
  for (const food of [false,true]) {
    await executeFlow(['star'], async (_, ticket) => {
      calls.push(ticket);
      return snapshot(87);
    }, () => {}, () => false, food);
  }
  expect(calls).toEqual(['star','star+food']);
  const net = {kind:'star' as const,last:'飞流星',meals:0,seconds:5};
  expect(progress({...snapshot(1),net,reason:'star_empty'})).toContain('已无可追踪的飞流星　捕获 1 颗');
});

it('services priority catches between steps without replacing the paused ticket', async () => {
  const events: string[] = [];
  await executeFlow(['water'], async (action, ticket) => {
    events.push(action + '/' + ticket);
    return snapshot(action === 'begin' ? 2 : 87);
  }, () => {}, () => false, false, async () => { events.push('star'); });
  expect(events).toEqual(['begin/water','star','step/3']);
  let cancelled = false;
  await executeFlow(['chop'], async (action) => {
    expect(action).toBe('begin');
    return snapshot(1);
  }, () => {}, () => cancelled, false, async () => { cancelled = true; });
});

it('mixes ground tasks with trees and beach pickup, keeping food opt-in', async () => {
  const calls: string[] = [];
  for (const food of [false,true]) {
    await executeFlow(['snow','mine','dig','pickup','chop'], async (_, ticket) => {
      calls.push(ticket);
      return snapshot(87);
    }, () => {}, () => false, food);
  }
  expect(calls).toEqual(['pickup,chop,dig,mine,snow','pickup,chop,dig,mine,snow+food']);
  expect(toggleActivity(['water'],'dig')).toEqual(['dig']);
  expect(toggleActivity(['dig','mine'],'farm')).toEqual(['farm']);
  expect(() => selection(['snow','insect'])).toThrow('独立');
});

it('tracks fishing separately and counts confirmed catches', () => {
  expect(toggleActivity(['chop'], 'fish')).toEqual(['fish']);
  expect(toggleActivity(['fish'], 'mine')).toEqual(['mine']);
  expect(() => selection(['fish','insect'])).toThrow('独立');
  expect(selection(['fish'])).toBe('fish');
  expect(usesFood(['fish'])).toBe(true);
  const net = { kind:'fish' as const, meals:0, seconds:23, last:'已钓获' };
  expect(progress({...snapshot(1), net})).toContain('已钓获 1 条');
  expect(progress({...snapshot(1), net, reason:'fish_idle'})).toContain('停止移动');
});

it('keeps shore catches separate from beach pickups and nets', async () => {
  expect(toggleActivity(['pickup','chop'], 'shore')).toEqual(['shore']);
  expect(toggleActivity(['shore'], 'insect')).toEqual(['insect']);
  expect(() => selection(['shore','pickup'])).toThrow('独立');
  const calls: string[] = [];
  for (const food of [false,true]) {
    await executeFlow(['shore'], async (_,ticket) => {
      calls.push(ticket);
      return snapshot(87);
    }, () => {}, () => false, food);
  }
  expect(calls).toEqual(['shore','shore+food']);
  const net = { kind:'shore' as const, meals:0, seconds:7, last:'海菠萝 · 已捕获' };
  expect(progress({...snapshot(1),net})).toContain('捕获 1 只');
});

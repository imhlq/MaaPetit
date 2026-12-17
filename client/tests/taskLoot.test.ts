import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { TaskLoot } from '../src/components/navigation/TaskLoot';
import type { TaskReceipt } from '../src/components/navigation/islandFlow';

const receipt: TaskReceipt = {
  verified: true, unverified: 0, file: 'logs/navigation/loot/example.json',
  totals: [
    { id: 30104, name: '碎木', recorded: 2, count: 3, before: 10, after: 13 },
    { id: 4, name: '食物', recorded: -1, count: -1, before: 1, after: 0 },
  ],
  points: [{ kind: 'chop', name: '杉树', xyz: [2, 0, 3], cleanup: true, changes: {30104: 2} }],
};

it('shows the corrected balance while preserving point observations and expenses', () => {
  const html = renderToStaticMarkup(createElement(TaskLoot, {receipt}));
  for (const text of ['按背包净变化修正', '碎木 +3', '碎木 +2', '食物 -1', '补拾', receipt.file!]) {
    expect(html).toContain(text);
  }
});

it('does not claim a matched inventory on a failed read or a failed write', () => {
  const html = renderToStaticMarkup(createElement(TaskLoot, {receipt: {
    ...receipt, verified: false, file: null, unverified: 1, points: [{ ...receipt.points[0], changes: null }],
  }}));
  expect(html).toContain('缺少起始或结束背包');
  expect(html).toContain('未确认');
  expect(html).toContain('写入失败');
});

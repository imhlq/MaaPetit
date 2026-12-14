import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import i18n from '../src/i18n';
import { CookingRecommendations } from '../src/components/CookingRecommendations';
import { defaultCookingFilters } from '../src/utils/cookingRecommendations';

vi.hoisted(() => vi.stubGlobal('localStorage', { getItem: () => 'zh-CN' }));

vi.mock('../src/stores/collectionStore', async importOriginal => ({
  ...await importOriginal<typeof import('../src/stores/collectionStore')>(),
  useCollection: () => ({
    busy: false,
    pantry: { counts: {30161: 8}, captured: '2026-12-14T00:00:00Z' },
    data: { members: [{id: 1, name: '绚烂果汁', sub: 401, unlocked: true}] },
  }),
}));

it('renders an unlocked recipe with stock, cost and no manual ingredient picker', async () => {
  await i18n.changeLanguage('zh-CN');
  const html = renderToStaticMarkup(createElement(CookingRecommendations, {
    filters: { ...defaultCookingFilters, unlock: 'unlocked' },
    onChange: vi.fn(), onSync: vi.fn(), onOpen: vi.fn(), renderBuff: () => null,
  }));
  expect(html).toContain('绚烂果汁');
  expect(html).toContain('余 6');
  expect(html).toContain('碎钱');
  expect(html).toContain('刷新食材和图鉴');
  expect(html).not.toContain('家常什锦饮');
  expect(html).not.toContain('指定材料');
});

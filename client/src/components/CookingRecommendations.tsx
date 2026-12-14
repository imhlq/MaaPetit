import { useMemo, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import clsx from 'clsx';
import { ChevronRight, Coins, RefreshCw, RotateCcw, Search, UtensilsCrossed, Zap } from 'lucide-react';
import { projectBook, syncCollection, useCollection } from '@/stores/collectionStore';
import { isTauri } from '@/utils/paths';
import {
  BUFF_FAMILIES, COOKING_APPLIANCES, DISH_CATEGORIES, formatMaterialCost, formatStaminaPerCoin,
  getApplianceLabel, getBuffFamilyLabel, getCategoryLabel, getQualityLabel, getRecipeName,
  getRecipeNote, getSlotLabel, type CuisineRecipe,
} from '@/utils/cuisineRecipes';
import { cookingDetails, cuisineById } from '@/utils/handbookCooking';
import {
  defaultCookingFilters, filterCooking, ingredientName, inventoryRecipes, type CookingFilters, type CookingRow,
} from '@/utils/cookingRecommendations';
import type { Ingredients } from '@/services/petitMemory';
import { HandbookItemIcon } from './handbook/HandbookItemIcon';
import { handbookSelected } from './handbook/HandbookUI';

const control = 'rounded-lg border border-border bg-bg-secondary px-2.5 py-1.5 text-xs text-text-primary';
const chip = 'rounded-lg border border-border bg-bg-secondary px-2.5 py-1.5 text-xs font-medium text-text-secondary hover:bg-bg-hover';

function Choices<T extends string>({ label, options, value, onChange }: {
  label: string; options: readonly (readonly [T, string])[]; value: T; onChange: (next: T) => void;
}) {
  return <div role="group" aria-label={label} className="flex flex-wrap items-center gap-1.5">
    <span className="mr-1 text-xs font-medium text-text-secondary">{label}</span>
    {options.map(([id, name]) => <button key={id} type="button" aria-pressed={value === id}
      onClick={() => onChange(id)} className={clsx(chip, value === id && handbookSelected)}>{name}</button>)}
  </div>;
}

type Props = {
  filters: CookingFilters;
  onChange: (next: CookingFilters) => void;
  onOpen: (id: string) => void;
  onSync: () => void;
  renderBuff: (recipe: CuisineRecipe) => ReactNode;
};

function Recommendation({ row, counts, unlock, onOpen, renderBuff }: Pick<Props, 'onOpen' | 'renderBuff'> & {
  row: CookingRow; counts: Ingredients; unlock: 'locked' | 'unlocked' | 'unknown';
}) {
  const { t, i18n } = useTranslation();
  const english = !i18n.language.startsWith('zh');
  const { recipe, plan, servings, slots, price, efficiency } = row;
  const detail = cookingDetails[recipe.name];
  const source = detail?.unlockSource || (detail?.level ? t('handbook.cookingLevel', { level: detail.level }) : getRecipeNote(recipe));
  const missing = plan.indexOf(null);
  const slotName = (i: number) => {
    const slot = recipe.ingredients[i];
    return (slot.quality === 'normal' ? '' : getQualityLabel(slot.quality) + ' · ') + getSlotLabel(slot);
  };
  return <article className="flex flex-col gap-3 rounded-xl border border-border bg-bg-elevated p-4 shadow-[var(--mp-card-shadow)]">
    <button type="button" onClick={() => onOpen(recipe.id)}
      className="group flex w-full items-center gap-3 text-left hover:text-accent">
      <HandbookItemIcon name={recipe.name} size={44} />
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-1.5 text-base font-semibold text-text-primary group-hover:text-accent">
          {getRecipeName(recipe)}<ChevronRight className="h-4 w-4 text-text-secondary" />
        </span>
        <span className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-text-secondary">
          {getApplianceLabel(recipe.appliance)} · {getCategoryLabel(recipe.category)} · {getQualityLabel(recipe.quality)}
          <span className={clsx(unlock === 'locked' && 'font-semibold text-amber-700 dark:text-amber-300')}>
            {unlock === 'locked' ? '未解锁' : unlock === 'unlocked' ? '已解锁' : '待核实'}
          </span>
        </span>
      </span>
      {servings > 0 ? <span className="shrink-0 rounded-lg bg-accent/10 px-3 py-1.5 text-sm font-medium text-text-primary">
        <strong className="text-lg tabular-nums">{servings}</strong> 份
      </span> : <span className="shrink-0 text-sm font-semibold text-amber-700 dark:text-amber-300">差 1 份</span>}
    </button>
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text-secondary tabular-nums">
      {recipe.stamina != null && <span className="inline-flex items-center gap-1 font-semibold text-text-primary">
        <Zap className="h-3.5 w-3.5 text-amber-500" />+{recipe.stamina} 力气</span>}
      {price != null && <span className="inline-flex items-center gap-1"><Coins className="h-3.5 w-3.5" />
        {t('cookingWorkbench.priceLabel', { price: formatMaterialCost(price) })}</span>}
      {efficiency != null && <span>{t('cookingWorkbench.staminaPerCoin', { ratio: formatStaminaPerCoin(efficiency) })}</span>}
    </div>
    <div className="flex flex-wrap items-center gap-1.5">
      {plan.map((id, i) => id === null ?
        <span key={i} className="rounded-lg border border-dashed border-amber-500/60 bg-amber-500/10 px-2 py-1.5 text-xs text-amber-700 dark:text-amber-300">
          缺 {slotName(i)}
        </span> :
        <span key={i} title={slotName(i)} className="inline-flex items-center gap-1 rounded-lg border border-border bg-bg-secondary py-1 pl-1 pr-2 text-xs text-text-primary">
          <HandbookItemIcon name={ingredientName(id)} size={23} />
          {ingredientName(id, english)}
          <span className="text-text-secondary tabular-nums">余 {counts[id] - plan.slice(0, i + 1).filter(v => v === id).length}</span>
        </span>)}
    </div>
    <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-border/70 pt-2.5">
      {renderBuff(recipe)}
      {unlock !== 'unlocked' && source && <span className="text-xs text-text-secondary">{source}</span>}
    </div>
    {slots.some(ids => ids.length > 1) && <details className="text-xs text-text-secondary">
      <summary className="cursor-pointer hover:text-text-primary">查看可替换食材和库存</summary>
      <div className="mt-2 max-h-44 space-y-2 overflow-auto rounded-lg bg-bg-secondary p-2 leading-relaxed">
        {slots.map((ids, i) => <p key={i}><strong>{slotName(i)} · </strong>
          {ids.map(id => ingredientName(id, english) + ' ×' + counts[id]).join('、') || '无库存'}
          {i === missing && ids.length > 0 && '（与其他位置共用，数量不足）'}
        </p>)}
      </div>
    </details>}
  </article>;
}

export function CookingRecommendations({ filters, onChange, onOpen, onSync, renderBuff }: Props) {
  const { t } = useTranslation();
  const { pantry, data, busy } = useCollection();
  const [error, setError] = useState('');
  const book = useMemo(() => projectBook(pantry?.bookUnavailable ? null : data, 'cooking',
    item => cuisineById.get(item.name)?.id), [data, pantry?.bookUnavailable]);
  const rows = useMemo(() => pantry ? inventoryRecipes(pantry.counts, filters.quality) : [], [pantry, filters.quality]);
  const { ready, missing } = useMemo(() => filterCooking(rows, book,
    pantry?.bookUnavailable ? { ...filters, unlock: 'all' } : filters), [rows, book, filters, pantry]);
  const visible = filters.showMissing ? missing : ready;
  const update = (changes: Partial<CookingFilters>) => onChange({ ...filters, ...changes });
  const all = t('cookingWorkbench.all');
  async function refresh() {
    setError('');
    try {
      await syncCollection('cooking');
      if (!useCollection.getState().pantry?.bookUnavailable) onSync();
    } catch (reason) {
      const errors: Record<string, string> = {
        game: '请启动一个游戏客户端并进入星球。', inventory: '未能确认库存，请进入星球后重试。',
        collection: '未能确认图鉴，请打开万象收藏后重试。', access: '当前权限无法读取游戏。',
        version: '当前游戏版本尚未适配。', catalog: '游戏数据目录需要更新。', timeout: '读取超时，请稍后重试。',
        'role changed': '已切换账号，请重新读取。', changed: '场景发生变化，请重新读取。',
      };
      setError(errors[reason instanceof Error ? reason.message : String(reason)] ?? '未能核实食材和图鉴，请稍后重试。');
    }
  }

  return <div className="space-y-4">
    <section className="space-y-3 rounded-xl border border-border bg-bg-primary p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <UtensilsCrossed className="h-5 w-5 text-accent" />
          <div>
            <h3 className="font-semibold text-text-primary">{pantry ? '库存食材 · ' + Object.keys(pantry.counts).length + ' 种' : '根据库存推荐菜谱'}</h3>
            <p className="mt-0.5 text-xs text-text-secondary">{pantry
              ? new Date(pantry.captured).toLocaleString() + ' 读取 · 库存变化后手动刷新'
              : '读取一次即可筛选和排序，切换页面不会重复读取。'}</p>
          </div>
        </div>
        <button type="button" disabled={busy || !isTauri()} onClick={refresh}
          className="inline-flex items-center gap-2 rounded-lg border border-accent/50 bg-accent/15 px-3 py-2 text-sm font-semibold text-text-primary hover:bg-accent/25 disabled:opacity-50">
          <RefreshCw className={clsx('h-4 w-4', busy && 'animate-spin')} />
          {busy ? '同步中…' : pantry ? '刷新食材和图鉴' : '读取食材和图鉴'}
        </button>
      </div>
      {!isTauri() && <p className="text-xs text-text-secondary">请在 MaaPetit 桌面端读取游戏库存。</p>}
      {pantry?.bookUnavailable && <p role="status" className="text-xs text-amber-700 dark:text-amber-300">
        已读取食材，暂时无法核实图鉴。当前按全部菜谱推荐，重新同步图鉴后可按解锁状态筛选。
      </p>}
      {error && <p role="alert" className="text-xs text-red-500">{error}{pantry && ' 仍显示上次结果。'}</p>}
      <div className="flex flex-wrap items-center gap-2 border-t border-border/70 pt-3">
        <label className="relative min-w-48 flex-1">
          <Search className="absolute left-2.5 top-2 h-4 w-4 text-text-secondary" />
          <input type="search" value={filters.query} onChange={e => update({ query: e.target.value })}
            placeholder={t('cookingWorkbench.searchPlaceholder')} aria-label="搜索菜谱" className={clsx(control, 'w-full pl-8!')} />
        </label>
        <select aria-label={t('cookingWorkbench.category')} value={filters.category} className={control}
          onChange={e => update({ category: e.target.value as CookingFilters['category'] })}>
          <option value="all">{t('cookingWorkbench.allCategories')}</option>
          {DISH_CATEGORIES.filter(c => !['miracle', 'mysterious'].includes(c.id)).map(c =>
            <option key={c.id} value={c.id}>{getCategoryLabel(c.id)}</option>)}
        </select>
        <select aria-label={t('cookingWorkbench.buff')} value={filters.buffFamily} className={control}
          onChange={e => update({ buffFamily: e.target.value as CookingFilters['buffFamily'] })}>
          <option value="all">{t('cookingWorkbench.allBuffs')}</option>
          {BUFF_FAMILIES.filter(b => b.id !== 'mystery').map(b =>
            <option key={b.id} value={b.id}>{getBuffFamilyLabel(b.id)}</option>)}
        </select>
        <button type="button" onClick={() => onChange(defaultCookingFilters)} className={clsx(control, 'inline-flex items-center gap-1 hover:bg-bg-hover')}>
          <RotateCcw className="h-3.5 w-3.5" />{t('cookingWorkbench.reset')}
        </button>
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-3">
        {!pantry?.bookUnavailable && <Choices label="图鉴" value={filters.unlock} onChange={unlock => update({ unlock })}
          options={[['all', all], ['unlocked', '已解锁'], ['locked', '未解锁']]} />}
        <Choices label={t('cookingWorkbench.appliance')} value={filters.appliance} onChange={appliance => update({ appliance })}
          options={([['all', all] as const, ...COOKING_APPLIANCES.filter(a => a.id !== 'any').map(a => [a.id, getApplianceLabel(a.id)] as const)])} />
        <Choices label={t('cookingWorkbench.ingredientQuality')} value={filters.quality} onChange={quality => update({ quality })}
          options={[['ignore', '不限'], ['normal_only', '仅普通'], ['up_to_purple', '特优及以下']]} />
      </div>
      <Choices label="排序" value={filters.sort} onChange={sort => update({ sort })}
        options={[['servings', '份数降序'], ['stamina_desc', t('cookingWorkbench.sortStamina')],
          ['efficiency_desc', t('cookingWorkbench.sortEfficiency')], ['price_desc', t('cookingWorkbench.sortPrice')],
          ['default', t('cookingWorkbench.sortDefault')]]} />
    </section>
    {pantry && <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Choices label="库存匹配" value={filters.showMissing ? 'missing' : 'ready'}
          onChange={id => update({ showMissing: id === 'missing' })}
          options={[['ready', '食材齐全 · ' + ready.length], ['missing', '只差一份 · ' + missing.length]]} />
        {!pantry.bookUnavailable && <span className="text-xs text-text-secondary">已解锁 {book.unlocked.size} · 未解锁 {book.locked.size} · 待核实 {book.unknown}</span>}
      </div>
      <p className="text-xs leading-relaxed text-text-secondary">
        每道菜单独估算最多份数，可混用替代食材。按现有库存展示一份的低价搭配，余量按取用顺序显示。
        未计等级和任务限制，自由烹饪可能命中其他配方。
      </p>
      {visible.length ? <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr))]">
        {visible.map(row => <Recommendation key={row.recipe.id} row={row} counts={pantry.counts}
          unlock={book.unlocked.has(row.recipe.id) ? 'unlocked' : book.locked.has(row.recipe.id) ? 'locked' : 'unknown'}
          onOpen={onOpen} renderBuff={renderBuff} />)}
      </div> : <div className="rounded-xl border border-dashed border-border p-8 text-center text-sm text-text-secondary">
        {t('cookingWorkbench.noMatch')}
        <button type="button" className="ml-3 font-semibold text-text-primary underline" onClick={() => onChange(defaultCookingFilters)}>
          {t('cookingWorkbench.clearFilters')}
        </button>
      </div>}
    </>}
  </div>;
}

import { useRadarReady } from '@/stores/radarStore';
import { toast } from 'sonner';
import { useMemo, useState, type SetStateAction } from 'react';
import { useRole, useCollection, projectBook, type Book } from '@/stores/collectionStore';
import type { Member } from '@/services/petitMemory';

// Imported values are never written to the manual list. The original unscoped
// key remains the local planner for users without an active account.
export function useBookProgress<T extends string | number>(
  book: Book, key: string, load: (key: string) => Set<T>, resolve: (item: Member) => T | undefined,
) {
  const enhanced = useRadarReady();
  const account = useRole();
  const role = enhanced ? account : null;
  const scoped = role ? key + '.' + role : key;
  const snapshot = useCollection(s => enhanced ? s.data : null);
  const game = useMemo(() => projectBook(snapshot, book, resolve), [snapshot, book, resolve]);
  const [local, setLocal] = useState(() => ({ key: scoped, values: load(scoped), failed: false }));
  if (local.key !== scoped) setLocal({ key: scoped, values: load(scoped), failed: false });
  const [planning, setPlanning] = useState(false);
  const manual = local.values;
  const owned = useMemo(() => {
    if (!snapshot || planning) return manual;
    // Unknowns and planner-only extensions are not game unlocks.
    return new Set(game.unlocked);
  }, [manual, game, planning, snapshot]);
  function setOwned(update: SetStateAction<Set<T>>) {
    if (snapshot && !planning) {
      toast.info('游戏进度只读。点击顶部游戏进度切换到手动规划后即可编辑。');
      return;
    }
    const values = typeof update === 'function' ? update(manual) : update;
    let failed = false;
    try { localStorage.setItem(scoped, JSON.stringify([...values])); }
    catch { failed = true; }
    setLocal({ key: scoped, values, failed });
  }
  return { owned, setOwned, saveFailed: local.failed, status: {
    enhanced, manualCount: manual.size, planning, setPlanning, count: game.unlocked.size, total: game.total,
    unknown: game.unknown, missing: game.missing,
  } };
}

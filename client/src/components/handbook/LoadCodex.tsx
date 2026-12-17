import { useRadarReady } from '@/stores/radarStore';
import { toast } from 'sonner';
import { syncCollection, useCollection, useRole } from '@/stores/collectionStore';

export function LoadCodex({ status }: { status: {
  planning: boolean; setPlanning: (manual: boolean) => void;
  count: number; total: number; unknown: number; missing: number;
} }) {
  const { data, busy, duration, saved } = useCollection();
  const role = useRole();
  if (!useRadarReady()) return null;
  async function load() {
    try {
      const result = await syncCollection();
      status.setPlanning(false);
      const state = useCollection.getState();
      const count = result.members.filter(m => m.unlocked === true).length;
      const unknown = result.members.filter(m => m.unlocked === null).length;
      toast.success(`四页共解锁 ${count} 项${unknown ? '，待核实 ' + unknown + ' 项' : ''} · ${state.duration} ms`);
      if (!state.saved) toast.info(roleMessage());
    } catch (error) {
      const reasons: Record<string,string> = {
        catalog: '游戏数据与目录不一致，请更新目录', game: '请启动一个游戏客户端',
        version: '游戏版本待适配', timeout: '读取超时，请重新同步', access: '无法以当前权限读取游戏',
        budget: '已达到读取上限，请回到游戏后重试', changed: '场景或时间窗口已切换，请重新同步',
      };
      toast.error(typeof error === 'string' && reasons[error] ? reasons[error] :
        error instanceof Error && error.message === 'role changed' ? '账号已切换，已丢弃本次结果' :
        '同步失败，保留上次记录。请确认游戏已启动并打开过万象收藏。');
    }
  }
  function roleMessage() {
    return role ? '本次仅在当前窗口显示，未写入账号存档' : '未关联账号，仅临时预览';
  }
  const hint = data ? [
    new Date(data.captured).toLocaleString(), duration ? duration + ' ms' : '历史快照',
    !role ? '未关联账号' : saved || !duration ? '账号存档' : '仅临时预览',
    '点击切换游戏进度与本地规划。规划含默认花色与扩展条目。待核实 ' + status.unknown + ' 项。',
  ].join(' · ') : '';
  return <>
    {data && <button type="button" className="mp-btn mp-btn-sm" title={hint}
      onClick={() => status.setPlanning(!status.planning)}>
      {status.planning ? '手动规划' : `游戏 ${status.count}/${status.total}`}
      {(status.unknown || status.missing) ? ' · 待核实' : ''}
    </button>}
    <button type="button" className="mp-btn mp-btn-sm" disabled={busy} onClick={load}
      title="一次同步生物、作物、花卉和料理，保留手动规划">{busy ? '同步中…' : '同步图鉴'}</button>
  </>;
}

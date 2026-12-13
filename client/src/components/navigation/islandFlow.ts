export const activities = [
  { key: 'pickup', name: '采集', detail: '碎贝壳、珊瑚枝', color: '#b83278', enabled: true },
  { key: 'chop', name: '砍树', detail: '无挂果、可砍三次', color: '#97520d', enabled: true },
  { key: 'farm', name: '自动浇田', detail: '独立执行 · 作物幼苗', color: '#15803d', enabled: true },
  { key: 'water', name: '自动浇花', detail: '本星浇花 · 好友助浇', color: '#0284c7', enabled: true },
  { key: 'fish', name: '钓鱼', detail: '待接入', color: '', enabled: false },
] as const;

export type Activity = typeof activities[number]['key'];
export type Survey = {
  points: { kind: Activity; id: number; pos: [number, number] }[];
  pos: [number, number];
  beds?: number;
  assisting?: boolean;
  watering?: 'farm' | 'water';
  missingTrees: boolean;
  total: number;
  done: number;
  skipped: number;
  ticket: string | null;
  reason: string | null;
};

export function wateringTask(keys: Activity[]) {
  return keys.find(k => k === 'water' || k === 'farm');
}

export function toggleActivity(keys: Activity[], key: Activity): Activity[] {
  if (keys.includes(key)) return keys.filter(k => k !== key);
  if (key === 'water' || key === 'farm') return [key];
  return [...keys.filter(k => k !== 'water' && k !== 'farm'), key];
}

export function selection(keys: Activity[]) {
  const task = wateringTask(keys);
  if (task && keys.some(k => k !== task)) throw new Error('浇田、浇花只能分别独立执行');
  return activities.filter(a => a.enabled && keys.includes(a.key)).map(a => a.key).join(',');
}

const reasons: Record<string, string> = {
  water_stamina: '浇水耐力不足，请补充耐力或开启自动进食后重试',
  no_stamina: '体力不足，已保留剩余砍树任务。补充体力后可重新开始',
  food_unconfirmed: '未确认快捷食物生效，请检查游戏状态',
  tree_changed: '树木状态已变化，已停止重复挥砍',
  unreachable: '剩余目标没有可达站位',
  switch_failed: '未能切换斧头',
  tool_unconfirmed: '未能确认当前工具',
  hit_unconfirmed: '未确认命中，请检查体力和工具',
  alignment_timeout: '人物对准超时',
  drop_unconfirmed: '未检测到掉落物提示',
  prompt_unconfirmed: '未检测到拾取提示',
  pickup_unconfirmed: '未确认拾取结果',
  pickup_changed: '拾取位置或提示已变化',
};

export function progress(s: Survey) {
  const label = s.reason ? (reasons[s.reason] ?? '已暂停 · ' + s.reason)
    : s.ticket ? '执行中 · F8 停止' : s.total ? '本轮结束' : '没有符合条件的目标';
  if (s.watering === 'farm') return label + '　已浇 ' + s.done + ' / ' + s.total + ' 格';
  if (s.assisting) return label + '　已帮好友浇花 ' + s.done + ' / ' + s.total + ' 株';
  if (s.beds !== undefined) return label + '　已浇 ' + s.done + ' / ' + s.total + ' 株';
  return label + '　完成 ' + s.done + ' / ' + s.total + '　跳过 ' + s.skipped;
}

export async function executeFlow(keys: Activity[], request: (action: string, ticket: string) => Promise<Survey>,
  update: (s: Survey) => void, cancelled: () => boolean, allowFood = false) {
  const kinds = selection(keys);
  if (!kinds) throw new Error('请先选择任务');
  let s = await request('begin', allowFood && (keys.includes('chop') || wateringTask(keys)) ? kinds + '+food' : kinds);
  update(s);
  while (s.ticket && !cancelled()) {
    s = await request('step', s.ticket);
    update(s);
  }
}

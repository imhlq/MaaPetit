export const activities = [
  { key: 'pickup', name: '采集', detail: '碎贝壳、珊瑚枝', color: '#b83278', enabled: true },
  { key: 'chop', name: '砍树', detail: '无挂果、可砍三次', color: '#97520d', enabled: true },
  { key: 'dig', name: '挖土包', detail: '铲子 · 仅普通土包', color: '#a16207', enabled: true },
  { key: 'mine', name: '挖矿', detail: '挖除矿体 · 拾取矿物', color: '#475569', enabled: true },
  { key: 'snow', name: '扫雪堆', detail: '仅清扫雪堆 · 跳过雪人', color: '#0891b2', enabled: true },
  { key: 'farm', name: '自动浇田', detail: '独立执行 · 作物幼苗', color: '#15803d', enabled: true },
  { key: 'water', name: '自动浇花', detail: '本星浇花 · 好友助浇', color: '#0284c7', enabled: true },
  { key: 'shore', name: '自动赶海', detail: '追踪潮间带生物 · 自动夹取', color: '#0d9488', enabled: true },
  { key: 'insect', name: '自动捕虫', detail: '追踪虫位 · 自动挥网', color: '#7c3aed', enabled: true },
  { key: 'star', name: '捕获飞流星', detail: '持续监测 · 优先捕获', color: '#c2410c', enabled: true },
  { key: 'fish', name: '自动钓鱼', detail: '雷达选岸 · 自动收线', color: '#0891b2', enabled: true },
] as const;

export type Activity = typeof activities[number]['key'];
export type Survey = {
  points: { kind: Activity; id: number; pos: [number, number] }[];
  pos: [number, number];
  net?: { kind?: 'shore' | 'fish' | 'insect' | 'star'; meals: number; last: string; seconds: number };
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

export function soloTask(keys: Activity[]) {
  return keys.find(k => k === 'shore' || k === 'fish' || k === 'star' || k === 'insect' || k === 'water' || k === 'farm');
}

export function toggleActivity(keys: Activity[], key: Activity): Activity[] {
  if (keys.includes(key)) return keys.filter(k => k !== key);
  if (soloTask([key])) return [key];
  return [...keys.filter(k => !soloTask([k])), key];
}

export function selection(keys: Activity[]) {
  const task = soloTask(keys);
  if (task && keys.some(k => k !== task)) throw new Error('浇田、浇花、钓鱼、赶海、捕虫和捕获飞流星只能分别独立执行');
  return activities.filter(a => a.enabled && keys.includes(a.key)).map(a => a.key).join(',');
}

const reasons: Record<string, string> = {
  fish_empty: '附近没有可追踪的鱼影',
  fish_failures: '连续 5 个目标未钓获，已停止',
  fish_time: '已到本轮钓鱼时间上限',
  fish_tool: '未确认装备鱼竿',
  fish_stopped: '钓鱼中断，请检查游戏状态',
  fish_idle: '未确认收竿后恢复行动，已停止移动',
  star_empty: '已无可追踪的飞流星',
  shore_empty: '没有可追踪的赶海生物',
  net_empty: '已无可追踪的昆虫',
  net_failures: '连续 5 个目标未捕获，已停止',
  net_time: '已到本轮时间上限',
  net_stamina: '体力不足，请检查快捷食物',
  unexpected_screen: '请检查捕捉工具和游戏界面',
  site_changed: '目标已变化，未使用工具',
  clear_unconfirmed: '未确认清扫提示或雪堆仍在',
  dig_unconfirmed: '未确认土包消失或获得物品',
  mine_unconfirmed: '未确认矿体彻底挖除，未计为完成',
  water_stamina: '浇水耐力不足，请补充耐力或开启自动进食后重试',
  no_stamina: '体力不足，已保留剩余工具任务。补充体力后可重新开始',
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
  if (s.net?.kind === 'fish') return [label, `已钓获 ${s.done} 条 · 跳过 ${s.skipped} 个目标`,
    s.net.last, `${s.net.seconds} 秒 · 进食 ${s.net.meals} 次`].filter(Boolean).join('　');
  const unit = s.net?.kind === 'star' ? '颗' : '只';
  if (s.net) return [label, `捕获 ${s.done} ${unit} · 跳过 ${s.skipped} ${unit}`,
    s.net.last, `${s.net.seconds} 秒 · 进食 ${s.net.meals} 次`].filter(Boolean).join('　');
  if (s.watering === 'farm') return label + '　已浇 ' + s.done + ' / ' + s.total + ' 格';
  if (s.assisting) return label + '　已帮好友浇花 ' + s.done + ' / ' + s.total + ' 株';
  if (s.beds !== undefined) return label + '　已浇 ' + s.done + ' / ' + s.total + ' 株';
  return label + '　完成 ' + s.done + ' / ' + s.total + '　跳过 ' + s.skipped;
}

export function usesFood(keys: Activity[]) {
  return keys.some(k => ['chop','dig','mine','insect','farm','water','star','fish','shore'].includes(k));
}

export async function executeFlow(keys: Activity[], request: (action: string, ticket: string) => Promise<Survey>,
  update: (s: Survey) => void, cancelled: () => boolean, allowFood = false,
  priority?: () => Promise<void>) {
  const kinds = selection(keys);
  if (!kinds) throw new Error('请先选择任务');
  let s = await request('begin', allowFood && usesFood(keys) ? kinds + '+food' : kinds);
  update(s);
  while (s.ticket && !cancelled()) {
    if (priority) {
      await priority();
      if (cancelled()) break;
    }
    s = await request('step', s.ticket);
    update(s);
  }
}

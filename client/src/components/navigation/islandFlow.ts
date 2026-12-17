export const activities = [
  { key: 'pickup', name: '采集', detail: '碎贝壳、珊瑚枝、散落木材', color: '#b83278', enabled: true },
  { key: 'chop', name: '砍树', detail: '砍完每棵树再拾取果实和木材', color: '#97520d', enabled: true },
  { key: 'dig', name: '挖土包', detail: '铲子 · 仅普通土包', color: '#a16207', enabled: true },
  { key: 'mine', name: '挖矿', detail: '挖除矿体 · 拾取矿物', color: '#475569', enabled: true },
  { key: 'snow', name: '扫雪堆', detail: '仅清扫雪堆 · 跳过雪人', color: '#0891b2', enabled: true },
  { key: 'farm', name: '自动浇田', detail: '独立执行 · 作物幼苗', color: '#15803d', enabled: true },
  { key: 'harvest', name: '全岛采花', detail: '长按收获 · 可选铲变异花', color: '#db2777', enabled: true },
  { key: 'uproot', name: '清理变异花株', detail: '普通花田 · 铲起后填平', color: '#be185d', enabled: true },
  { key: 'water', name: '自动浇花', detail: '本星浇花 · 好友助浇', color: '#0284c7', enabled: true },
  { key: 'shore', name: '自动赶海', detail: '追踪潮间带生物 · 自动夹取', color: '#0d9488', enabled: true },
  { key: 'insect', name: '自动捕虫', detail: '追踪虫位 · 自动挥网', color: '#7c3aed', enabled: true },
  { key: 'star', name: '捕获飞流星', detail: '持续监测 · 优先捕获', color: '#c2410c', enabled: true },
  { key: 'fish', name: '自动钓鱼', detail: '雷达选岸 · 自动收线', color: '#0891b2', enabled: true },
] as const;

export type Activity = typeof activities[number]['key'];
export const harvestOptions = [
  {key: 'none', label: '不铲变异花'},
  {key: 'before', label: '铲变异花（收获前）'},
  {key: 'after', label: '铲变异花（收获后）'},
] as const;
export type HarvestMode = typeof harvestOptions[number]['key'];
export function harvestTicket(mode: HarvestMode) {
  return mode === 'none' ? 'harvest' : 'harvest-' + mode;
}
export type CaptureOrder = { locked: boolean; quality: boolean };
export const defaultCaptureOrder: CaptureOrder = { locked: true, quality: false };

export function captureTicket(task: string, order = defaultCaptureOrder) {
  if (!task.split(',').some(isCapture)) return task;
  if (order.locked) return order.quality ? task + '+both' : task;
  return task + (order.quality ? '+quality' : '+nearby');
}

type CaptureCounts = { identified: number; known: number; locked: number; gold: number; purple: number };

export function captureSummary(counts: CaptureCounts | null | undefined, total: number) {
  if (!counts) return { locked: '—', quality: '—', detail: '' };
  const { identified, known, locked, gold, purple } = counts;
  const detail = [
    identified ? '金色 ' + gold + ' · 紫色 ' + purple : '',
    total > identified ? '物种未确认 ' + (total - identified) : '',
    identified > known ? '图鉴状态未知 ' + (identified - known) : '',
  ].filter(Boolean).join(' · ');
  return {
    locked: total && !known ? '—' : String(locked),
    quality: total && !identified ? '—' : String(gold + purple),
    detail,
  };
}

export type TaskReceipt = {
  verified: boolean;
  unverified: number;
  file: string | null;
  totals: { id: number; name: string; recorded: number; count: number; before: number | null; after: number | null }[];
  points: { kind: Activity; name: string; cleanup: boolean; xyz: number[]; changes: Record<string, number> | null }[];
};

export type Survey = {
  mixed?: { active: string; meals: number; seconds: number; last: string;
    results: {kind: Activity; done: number; skipped: number; reason?: string | null}[] };
  loot?: TaskReceipt | null;
  captureCounts?: CaptureCounts | null;
  priorityWarning?: string;
  harvest?: { mode: HarvestMode; phase: 'pick' | 'dig'; ripe: number; picked: number; holds: number; digs: number; filled: number };
  points: { kind: Activity; id: number; pos: [number, number] }[];
  pos: [number, number];
  net?: { kind?: 'shore' | 'fish' | 'insect' | 'star'; meals: number; last: string; seconds: number };
  uprooted?: Record<string, number> | null;
  beds?: number;
  bedCounts?: { ordinary: number; mutant: number; unknown: number } | null;
  assisting?: boolean;
  watering?: 'farm' | 'water';
  missingTrees: boolean;
  total: number;
  done: number;
  skipped: number;
  ticket: string | null;
  reason: string | null;
};

export function isCapture(k: string) {
  return k === 'fish' || k === 'shore' || k === 'insect';
}

const independent = (k: Activity) => ['star','water','farm','uproot','harvest'].includes(k);

export function soloTask(keys: Activity[]) {
  return keys.find(k => independent(k) || (keys.length === 1 && isCapture(k)));
}

export function toggleActivity(keys: Activity[], key: Activity): Activity[] {
  if (keys.includes(key)) return keys.filter(k => k !== key);
  if (independent(key)) return [key];
  return [...keys.filter(k => !independent(k) &&
    (key === 'pickup' || k === 'pickup' || isCapture(k) === isCapture(key))), key];
}

export function selection(keys: Activity[]) {
  const chosen = activities.filter(a => a.enabled && keys.includes(a.key)).map(a => a.key);
  if (chosen.length > 1 && (chosen.some(independent) ||
      (chosen.some(isCapture) && chosen.some(k => !isCapture(k) && k !== 'pickup'))))
    throw new Error('该组合包含独立任务。钓鱼、捕虫、赶海可以与采集混编。');
  return chosen.join(',');
}

export function surveyKind(keys: Activity[]) {
  return keys.some(isCapture) ? selection(keys) : soloTask(keys);
}

const reasons: Record<string, string> = {
  fish_empty: '附近没有可追踪的鱼影',
  fish_failures: '连续 5 个目标未钓获，已停止',
  fish_tool: '未确认装备鱼竿',
  fish_stopped: '钓鱼中断，请检查游戏状态',
  fish_idle: '未确认收竿后恢复行动，已停止移动',
  star_empty: '已无可追踪的飞流星',
  shore_empty: '没有可追踪的赶海生物',
  net_empty: '已无可追踪的昆虫',
  net_failures: '连续 5 个目标未捕获，已停止',
  camera_unavailable: '相机朝向未恢复，已暂停追踪并保留目标',
  net_stamina: '体力不足，请检查快捷食物',
  unexpected_screen: '请检查捕捉工具和游戏界面',
  site_changed: '目标已变化，未使用工具',
  snow_prompt_missing: '未识别到雪堆的清扫提示',
  clear_unconfirmed: '已尝试清扫，未确认雪堆消失或获得物品',
  uproot_unconfirmed: '铲起结果未确认，请检查原格和背包，已暂停',
  fill_unconfirmed: '花株已铲起，填平未确认，请检查原坑',
  dig_unconfirmed: '未确认土包消失或获得物品',
  mine_unconfirmed: '未确认矿体彻底挖除，未计为完成',
  water_stamina: '浇水耐力不足，请补充耐力或开启自动进食后重试',
  no_stamina: '体力不足，已保留剩余工具任务。补充体力后可重新开始',
  food_unconfirmed: '未确认快捷食物生效，请检查游戏状态',
  tree_changed: '树木状态已变化，已停止重复挥砍',
  unreachable: '剩余目标没有可达站位',
  switch_failed: '未能切换目标工具',
  shovel_unconfirmed: '未能确认铲子或精准模式',
  tool_unconfirmed: '未能确认当前工具',
  hit_unconfirmed: '未能核对树木剩余次数，已跳过该树',
  alignment_timeout: '人物对准超时',
  drop_unconfirmed: '未检测到掉落物提示',
  drop_snapshot_missing: '本轮结束，未收到新快照的拾取点已计入跳过',
  prompt_unconfirmed: '未检测到拾取提示',
  pickup_unconfirmed: '未确认拾取结果',
  pickup_changed: '拾取位置或提示已变化',
};

export function progress(s: Survey) {
  const label = s.reason ? (reasons[s.reason] ?? '已暂停 · ' + s.reason)
    : s.ticket ? '执行中 · F8 停止' : s.total ? '本轮结束' : '没有符合条件的目标';
  if (s.mixed) {
    const results = s.mixed.results.map(r => {
      const name = activities.find(a => a.key === r.kind)?.name.replace('自动', '') ?? r.kind;
      return name + ' ' + r.done + (r.reason && r.reason !== s.reason ? '（' + (reasons[r.reason] ?? r.reason) + '）' : '');
    });
    return [label, s.mixed.seconds + ' 秒', ...results, '跳过 ' + s.skipped, '进食 ' + s.mixed.meals + ' 份', s.mixed.last].filter(Boolean).join('　');
  }
  if (s.net?.kind === 'fish') return [label, `已钓获 ${s.done} 条 · 跳过 ${s.skipped} 个目标`,
    s.net.last, `${s.net.seconds} 秒 · 进食 ${s.net.meals} 次`].filter(Boolean).join('　');
  const unit = s.net?.kind === 'star' ? '颗' : '只';
  if (s.net) return [label, `捕获 ${s.done} ${unit} · 跳过 ${s.skipped} ${unit}`,
    s.net.last, `${s.net.seconds} 秒 · 进食 ${s.net.meals} 次`].filter(Boolean).join('　');
  if (s.harvest) {
    const h = s.harvest;
    const phase = s.ticket ? (h.phase === 'pick' ? '采花中' : '铲花中') : label;
    const dug = Object.values(s.uprooted ?? {}).reduce((n, v) => n + v, 0);
    const cleanup = h.digs ? `　铲起 ${dug}/${h.digs} 株　填平 ${h.filled} 处` : '';
    return `${phase}　采花 ${h.picked}/${h.ripe} 株　长按 ${h.holds} 次` + cleanup + (s.skipped ? `　跳过 ${s.skipped}` : '');
  }
  if (s.uprooted) {
    const dug = Object.values(s.uprooted).reduce((n, v) => n + v, 0);
    return `${label}　已铲起 ${dug} / ${s.total} 株　已填平 ${s.done} 处　跳过 ${s.skipped}`;
  }
  if (s.watering === 'farm') return label + '　已浇 ' + s.done + ' / ' + s.total + ' 格';
  if (s.assisting) return label + '　已帮好友浇花 ' + s.done + ' / ' + s.total + ' 株';
  if (s.beds !== undefined) return label + '　已浇 ' + s.done + ' / ' + s.total + ' 株';
  return label + '　完成 ' + s.done + ' / ' + s.total + '　跳过 ' + s.skipped;
}

export function usesFood(keys: Activity[], mode: HarvestMode = 'none') {
  if (keys.includes('harvest')) return mode !== 'none';
  return keys.some(k => ['chop','dig','mine','uproot','insect','farm','water','star','fish','shore'].includes(k));
}

export async function executeFlow(keys: Activity[], request: (action: string, ticket: string) => Promise<Survey>,
  update: (s: Survey) => void, cancelled: () => boolean, allowFood = false,
  priority?: () => Promise<void>, mode: HarvestMode = 'none',
  order: CaptureOrder = defaultCaptureOrder) {
  const selected = selection(keys);
  const kinds = selected === 'harvest' ? harvestTicket(mode) : captureTicket(selected, order);
  if (!kinds) throw new Error('请先选择任务');
  let s = await request('begin', allowFood && usesFood(keys, mode) ? kinds + '+food' : kinds);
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

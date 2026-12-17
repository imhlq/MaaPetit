import { captureSummary, defaultCaptureOrder, harvestOptions, harvestTicket, type HarvestMode, activities, usesFood, executeFlow, progress, toggleActivity, soloTask, surveyKind, isCapture, type Activity, type Survey } from "./islandFlow";
import { TaskLoot } from './TaskLoot';
import { useEffect, useRef, useState } from 'react';
import { reserveDailyWindow } from '../../services/explorationService';
import { refreshRadar, useRadar } from '../../stores/radarStore';
import { invoke } from '@tauri-apps/api/core';
import { useTranslation } from 'react-i18next';

const buttonClass = 'mp-btn mp-btn-sm';
const primaryClass = 'mp-btn mp-btn-primary';

type Point = [number, number];
type Radar = { sceneOnly?: boolean; center: Point; land: string; river: string; objects: string; bounds: number[];
  special?: { coins: number; items: { name: string; count: number }[] } | { items: null } | null;
  bank?: string; mixed?: string; unverified?: string; bridge?: string; ramp?: string;
  shoreLand?: string; shoreWater?: string };
type Watch = { points: Point[]; caught: number; limit: number; radius: number; attempts: number; last: string; ticket?: string; pos: Point };
type Trip = { route: Point[]; jumps: number[]; distance: number; ticket: string };
// The host owns a single reader. Close it after any outstanding step
// and before a newly mounted page opens its own map.
let idle = Promise.resolve();
let driving = false;
function call<T>(action: string, point?: Point, ticket?: string) {
  const result = idle.then(async () => {
    driving = ['begin', 'step', 'go', 'star_catch'].includes(action);
    try { return await invoke<T>('memory_navigation', { action, point, ticket }); }
    finally { driving = false; }
  });
  idle = result.then(() => {}, () => {});
  return result;
}
function interrupt(onError?: () => void) {
  if (!driving) return;
  // Bypass the queue, but finish sending before stop resets the signal.
  const signal = invoke('memory_navigation', { action: 'interrupt' }).catch(() => onError?.());
  idle = Promise.all([idle, signal]).then(() => {});
}
const xy = ([x, z]: Point) => x + ',' + (-z);

export default function NavigationMap() {
  const { t } = useTranslation();
  const readerOffline = useRadar(s => s.checked && !s.ready);
  const [captureOrder, setCaptureOrder] = useState(defaultCaptureOrder);
  const [harvestMode, setHarvestMode] = useState<HarvestMode>('none');
  const [allowFood, setAllowFood] = useState(true);
  const [tasks, setTasks] = useState(false);
  const [keys, setKeys] = useState<Activity[]>(['pickup', 'chop']);
  const [survey, setSurvey] = useState<Survey>();
  const [receipt, setReceipt] = useState<Survey["loot"]>();
  const [running, setRunning] = useState(false);
  const stop = useRef(false);
  const disposed = useRef(false);
  const enabled = useRef(false);
  const servicing = useRef(false);
  const needsStart = useRef(false);
  const [watching, setWatching] = useState(false);
  const [catching, setCatching] = useState(false);
  const [stars, setStars] = useState<Watch>();
  const solo = soloTask(keys);
  const net = keys.some(isCapture) || solo === 'star';
  const mixed = net && keys.length > 1;
  const selected = survey?.points.filter(p => keys.includes(p.kind)) ?? [];
  const counts = captureSummary(survey?.captureCounts, selected.filter(p => isCapture(p.kind)).length);
  const [map, setMap] = useState<Radar>();
  const [zoom, setZoom] = useState<number[]>();
  const [centered, setCentered] = useState(true);
  const box = zoom ?? map?.bounds;
  const [trip, setTrip] = useState<Trip>();
  const [pos, setPos] = useState<Point>();
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState('正在读取岛屿地图…');
  function fail(e: unknown) {
    setTrip(undefined);
    const message = e instanceof Error ? e.message : String(e);
    // The host drops NAV on transport errors. Keep the last survey for the summary only.
    const lost = ['reader', 'timeout', 'invalid', '导航异常'].includes(message);
    if (lost || message.endsWith('请刷新地图') || message.endsWith('刷新地图后重试') || message.startsWith('PetitRadar 已断开')) {
      disableWatch();
      setMap(undefined);
      setZoom(undefined);
      setStatus(lost ? '导航连接已中断，请刷新地图' : message);
    } else {
      setStatus(message);
    }
  }
  function disableWatch() {
    if (!enabled.current) return;
    enabled.current = false;
    setWatching(false);
    setStars(undefined);
    void call('star_off').catch(() => {});
  }
  async function serviceWatch() {
    if (!enabled.current || disposed.current || servicing.current) return;
    servicing.current = true;
    try {
      const initial = needsStart.current;
      needsStart.current = false;
      let w = await call<Watch>(initial ? 'star_on' : 'star_poll');
      if (!enabled.current || disposed.current) return;
      setStars(w); setPos(w.pos);
      if (w.ticket) {
        setCatching(true);
        w = await call<Watch>('star_catch', undefined, w.ticket);
        if (enabled.current && !disposed.current) { setStars(w); setPos(w.pos); }
      }
    } catch (e) {
      disableWatch();
      throw e;
    } finally {
      servicing.current = false;
      setCatching(false);
    }
  }
  function toggleWatch() {
    if (enabled.current) { disableWatch(); return; }
    enabled.current = true;
    needsStart.current = true;
    setWatching(true);
    if (running) return;
    setBusy(true);
    void serviceWatch().catch(fail).finally(() => setBusy(false));
  }
  useEffect(() => {
    if (!watching || busy || !tasks) return;
    const id = setInterval(() => { void serviceWatch().catch(fail); }, 1000);
    return () => clearInterval(id);
  }, [watching, busy, tasks]);
  async function scan(water: ReturnType<typeof surveyKind>, mode = harvestMode) {
    const s = await call<Survey>('survey', undefined, water === 'harvest' ? harvestTicket(mode) : water);
    setSurvey(s); setPos(s.pos);
    if (s.mixed) {
      setStatus(s.points.length ? '混合任务 · 已发现 ' + s.points.length + ' 个目标，按距离和优先级调度。' : '暂未发现所选目标。');
      return;
    }
    if (s.harvest) {
      const {ripe, digs} = s.harvest;
      setStatus(`待采 ${ripe} 株` + (mode === 'none' ? '，保留全部花株' : `，待铲 ${digs} 株`));
      return;
    }
    if (water === 'uproot') {
      setStatus(s.total ? `普通花田中有 ${s.total} 株变异花，含花苞。开始后逐株铲起并填平。` : '普通花田中没有可清理的变异花株');
      return;
    }
    if (water === 'shore') {
      setStatus(s.points.length ? `雷达发现 ${s.points.length} 只赶海生物，开始时重新定位。` : '暂未发现赶海生物，请稍后刷新地图。');
      return;
    }
    if (water === 'fish') {
      setStatus(s.points.length ? `发现 ${s.points.length} 个鱼影，开始时将重新选择可达岸边。` : '暂未发现鱼影，请稍后刷新地图。');
      return;
    }
    if (water === 'star') {
      setStatus(s.total ? `雷达发现 ${s.total} 颗飞流星，开始时将重新定位。` : '暂未发现飞流星，请稍后刷新地图。');
      return;
    }
    if (water === 'insect') {
      setStatus(s.total ? `雷达发现 ${s.total} 只昆虫，开始时将重新定位。` : '暂未发现昆虫，请稍后刷新地图。');
      return;
    }
    if (water) {
      if (water === 'farm') {
        setStatus(s.total ? `发现 ${s.beds} 片待浇农田，共 ${s.total} 格` : '没有待浇的作物幼苗');
        return;
      }
      const counts = s.bedCounts;
      const summary = counts ? `普通花田 ${counts.ordinary} 片，变异花田 ${counts.mutant} 片`
        + (counts.unknown ? `，待确认 ${counts.unknown} 片` : '') + '。' : '';
      setStatus(summary + (s.total ? `待浇 ${s.beds} 片，共 ${s.total} 株` : '没有待浇的连片花田'));
      return;
    }
    setStatus(s.missingTrees ? '树木状态未载入，请刷新地图。仍可单独采集。' : '勾选任务后，将从当前位置按路线成本逐点执行。');
  }
  function changeHarvest(mode: HarvestMode) {
    setHarvestMode(mode);
    setSurvey(undefined);
    setBusy(true);
    setStatus('正在核对全岛花株…');
    void scan('harvest', mode).catch(fail).finally(() => setBusy(false));
  }
  function toggle(key: Activity) {
    const next = toggleActivity(keys, key);
    setKeys(next);
    if (surveyKind(next) === surveyKind(keys)) return;
    setBusy(true); setSurvey(undefined); setStatus('正在扫描任务目标…');
    void scan(surveyKind(next)).catch(fail).finally(() => setBusy(false));
  }
  function mode(enabled: boolean) {
    setTasks(enabled); setTrip(undefined);
    if (!enabled) { disableWatch(); setStatus('点击绿地选点，滚轮缩放。'); return; }
    setBusy(true); setStatus('读取全岛资源…'); setSurvey(undefined);
    void scan(surveyKind(keys)).catch(fail).finally(() => setBusy(false));
  }
  function requestStop() {
    if (stop.current) return;
    stop.current = true;
    interrupt(() => setStatus('未能发送停止信号，请按 F8 停止。'));
    disableWatch();
    setStatus('停止中，正在等待释放按键和鼠标…');
  }
  async function finishRun() {
    try {
      if (disposed.current) return await idle;
      const result = await call<Pick<Survey, 'loot'>>('stop');
      if (result?.loot) setReceipt(result.loot);
      if (stop.current) setStatus('已停止。');
    } catch {
      fail('未能确认导航已停止，请按 F8 并刷新地图后重试');
    } finally {
      setRunning(false); setBusy(false);
    }
  }
  async function start() {
    if (!map || busy || servicing.current || !selected.length) return;
    stop.current = false;
    setReceipt(undefined);
    setBusy(true); setRunning(true); setStatus('正在切换到游戏并刷新资源，按 F8 停止。');
    let releaseWindow: (() => void) | undefined;
    try {
      // The resident controller also reacts to bites and pickup prompts.
      if (keys.includes('fish') || mixed || keys.includes('chop')) {
        setStatus(mixed ? '正在暂停常驻辅助，准备混合任务…' : solo === 'fish' ? '正在暂停常驻辅助，准备钓鱼…' : '正在暂停常驻辅助，准备砍树…');
        releaseWindow = await reserveDailyWindow();
        if (disposed.current || stop.current) return;
      }
      await executeFlow(keys, (action, ticket) => call<Survey>(action, undefined, ticket), s => {
        setSurvey(s); setPos(s.pos);
        if (!stop.current) setStatus(progress(s));
        if (s.loot) setReceipt(s.loot);
      }, () => stop.current, allowFood, () => serviceWatch(), harvestMode, captureOrder);
    } catch (e) { disableWatch(); fail(e); }
    finally {
      await finishRun();
      releaseWindow?.();
    }
  }
  async function confirmHome() {
    disableWatch();
    setBusy(true);
    try {
      await call('confirm_home');
      refresh();
    } catch (e) { fail(e); setBusy(false); }
  }
  function refresh() {
    disableWatch();
    setSurvey(undefined);
    setTrip(undefined); setBusy(true); setMap(undefined); setStatus('正在读取岛屿地图…');
    void call<Radar>('map').then(async m => {
      setMap(m); setZoom(undefined); setPos(m.center);
      setStatus('点击绿地选点，滚轮缩放。蓝色为水面，青色为复合格，沙色为岸面或水面缺口，棕色为桥，紫色为坡道。'
        + (m.unverified ? '灰色水道尚未核实。' : ''));
      if (tasks && !disposed.current) await scan(surveyKind(keys));
    }).catch(fail).finally(() => setBusy(false));
  }
  useEffect(() => {
    disposed.current = false;
    const timer = setTimeout(refresh, 0);
    return () => {
      enabled.current = false; disposed.current = true; stop.current = true;
      clearTimeout(timer); interrupt(); void call('close').catch(() => {});
    };
  }, []);
  function select(point: Point) {
    if (busy || tasks) return;
    setBusy(true); setTrip(undefined); setStatus('计算路线中…');
    void call<Trip>('route', point).then(t => {
      setTrip(t); setPos(t.route[0]);
      setStatus('路线 ' + t.distance.toFixed(2) + ' 米 · 跳跃 ' + t.jumps.length + ' 次');
    }).catch(fail).finally(() => setBusy(false));
  }
  function go() {
    if (!trip || busy) return;
    stop.current = false;
    setRunning(true); setBusy(true); setStatus('正在切换到游戏并出发，按 F8 停止。');
    void call<{ pos: Point; gap: number }>('go', undefined, trip.ticket).then(r => {
      setPos(r.pos); setStatus('已到达 · 距终点 ' + r.gap.toFixed(2) + ' 米');
    }).catch(fail).finally(() => { setTrip(undefined); return finishRun(); });
  }
  const locked = busy || catching || !map;
  return <section className="flex flex-1 min-h-0 flex-col text-text-primary" aria-labelledby="navigation-title">
    <header className="px-5 py-4 border-b border-border flex items-center justify-between gap-3">
      <h1 id="navigation-title" className="text-lg font-semibold">{t('islandNavigation.title')}</h1>
      <div className="flex flex-wrap gap-2">
        {map?.shoreLand && <label className="flex items-center gap-1 text-xs" title="按高度采样点显示岸线，取消勾选查看碰撞面。路线仍按导航网格计算。">
          <input type="checkbox" checked={centered} onChange={e => setCentered(e.target.checked)}/>岸线采样点居中
        </label>}
        {map?.sceneOnly && <button className={buttonClass} disabled={locked}
          title="仅在自己的星球使用，切换场景后失效" onClick={() => void confirmHome()}>确认当前在本星</button>}
        <button className={buttonClass} disabled={!zoom} onClick={() => setZoom(undefined)}>全岛</button><button className={buttonClass} disabled={busy || catching} onClick={refresh}>刷新地图</button>
      </div>
    </header>
    {readerOffline && <div role="status" className="flex items-center gap-3 px-5 py-2 text-sm bg-accent/10">
      普通读取暂不可用，系统会自动重试。寻路使用独立连接。
      <button className={buttonClass} onClick={() => void refreshRadar()}>重新检测</button>
    </div>}
    <div className="flex-1 overflow-y-auto min-h-0 p-5">

    <div className="space-y-3 text-sm">
      {map?.special && <details className="rounded-lg border border-border px-3 py-2">
        <summary className="cursor-pointer">
          特殊场景 · 特殊背包{map.special.items
            ? ` · ${map.special.items.length} 种物品 · 碎钱 ${map.special.coins.toLocaleString('zh-CN')}`
            : '未确认，请刷新地图'}
        </summary>
        <p className="mt-2 text-xs text-text-muted">显示读取地图时的背包，点击「刷新地图」更新。</p>
        <ul className="grid grid-cols-2 lg:grid-cols-4 gap-1 mt-2">
          {map.special.items?.map(({ name, count }, i) => <li key={i}>{name} ×{count}</li>)}
        </ul>
      </details>}
      <div className="flex flex-wrap items-center gap-2">
        <button className={tasks ? buttonClass : primaryClass} disabled={locked} aria-pressed={!tasks} onClick={() => mode(false)}>单点寻路</button>
        <button className={tasks ? primaryClass : buttonClass} disabled={locked} aria-pressed={tasks} onClick={() => mode(true)}>全岛任务</button>
        {tasks && <button className={buttonClass + ' ml-auto'} disabled={locked} onClick={() => mode(true)}>重扫资源</button>}
      </div>
      {tasks && <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
        <p className="col-span-full text-xs text-text-muted">采集可与钓鱼、捕虫、赶海一起执行，也可与砍树、挖土包、挖矿、扫雪堆一起执行。切换组别时保留已选的采集。</p>
        {activities.map(a => a.key === 'star' ?
          <label key={a.key} className={'flex items-center gap-2 p-2 rounded-lg border cursor-pointer ' +
            (watching ? 'bg-accent/10 border-accent/60' : 'border-border')}>
            <input type="checkbox" aria-label={a.name} checked={watching}
              disabled={!watching && ((locked && !running) || !map || catching)} onChange={toggleWatch}/>
            <span><span className="flex items-center gap-1.5 font-medium">{a.name}
              <span className="rounded-full w-2 h-2" style={{ background: a.color }}/>{stars?.points.length}
            </span><span className="block text-xs text-text-muted">{a.detail}</span></span>
          </label> : <label key={a.key} className={'flex items-center gap-2 p-2 rounded-lg border border-border ' +
          (!a.enabled ? 'opacity-50' : keys.includes(a.key) ? 'bg-accent/10 border-accent/60 cursor-pointer' : 'cursor-pointer')}>
          <input type="checkbox" aria-label={a.name} checked={keys.includes(a.key)} disabled={!a.enabled || locked}
            onChange={() => toggle(a.key)}/>
          <span><span className="flex items-center gap-1.5 font-medium">{a.name}
            {a.enabled && <><span className="rounded-full w-2 h-2" style={{ background: a.color }}/>
              {(mixed ? keys.includes(a.key) : soloTask([a.key]) === solo) ? (survey?.points.filter(p => p.kind === a.key).length ?? '…') : null}</>}
          </span><span className="block text-xs text-text-muted">{a.detail}</span></span>
        </label>)}
      </div>}
      {tasks && watching && <div role="status" className="text-sm rounded-lg bg-accent/10 px-3 py-2">
        <strong>{catching ? '正在优先捕获飞流星' : !stars ? (running ? '当前动作结束后启动监测' : '正在启动雷达…') : stars.caught >= stars.limit ? '今日已完成 · 下次重置后自动恢复' : '飞流星监测中'}</strong>
        {stars && `　今日已捕获 ${stars.caught} / ${stars.limit} 颗　今日尝试 ${stars.attempts} 次　${stars.last}`}
        <div className="text-xs text-text-muted">监测角色周围 {stars?.radius ?? 15} 米内的飞流星，橙点表示目标。每天北京时间 6 点重置。发现后暂停当前任务，尝试捕获后继续。监测期间请保持游戏在室外，优先捕获不自动进食。离开全岛任务或刷新地图会关闭监测。</div>
      </div>}
      {tasks && net && solo !== 'star' && <fieldset disabled={locked} className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <legend className="sr-only">目标优先级</legend>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={captureOrder.locked}
            onChange={e => setCaptureOrder({...captureOrder, locked: e.target.checked})} />
          优先未解锁
          <span className="rounded-full bg-accent/10 px-2 text-sm font-medium tabular-nums">{counts.locked}</span>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={captureOrder.quality}
            onChange={e => setCaptureOrder({...captureOrder, quality: e.target.checked})} />
          优先高品质
          <span className="rounded-full bg-accent/10 px-2 text-sm font-medium tabular-nums">{counts.quality}</span>
        </label>
        <p className="text-xs text-text-muted">
          {captureOrder.locked && captureOrder.quality ? '先选图鉴未解锁物种，同组按金色、紫色、普通排序。'
            : captureOrder.quality ? '物种品质从高到低为金色、紫色、普通。'
            : captureOrder.locked ? '优先补齐图鉴，已解锁物种仍可捕获。' : '按原有距离和路线成本选择目标。'}
          {keys.includes('fish') && (captureOrder.quality || captureOrder.locked) && '仅对能确认鱼种的鱼影加优先级。'}
        </p>
        {counts.detail && <p className="w-full text-xs text-text-muted tabular-nums" role="status">
          按当前地图目标计数，可重叠 · {counts.detail}
        </p>}
        {running && survey?.priorityWarning && <p role="status" className="text-xs">{survey.priorityWarning}</p>}
      </fieldset>}
      {tasks && solo === 'harvest' && <fieldset disabled={locked} className="flex flex-wrap gap-x-5 gap-y-2">
        <legend className="sr-only">变异花处理方式</legend>
        {harvestOptions.map(o => <label key={o.key} className="flex items-center gap-1.5">
          <input type="radio" name="harvestMode" checked={harvestMode === o.key}
            onChange={() => changeHarvest(o.key)} />{o.label}
        </label>)}
        <p className="w-full text-xs text-text-muted">
          {harvestMode === 'none' ? '采摘花田内的成熟花，保留花株。' :
            (harvestMode === 'before' ? '先铲再采，铲起的植株不摘花。' : '先采再铲，按原位核对收获后的花苞。') +
            '仅铲普通花田的变异株和花苞，逐株填平。'}
        </p>
      </fieldset>}
      {tasks && usesFood(keys, harvestMode) && <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={allowFood} disabled={locked} onChange={e => setAllowFood(e.target.checked)} />
        自动进食 · {solo && !net ? '耐力不足时' : '饥饿值为零时'}使用已配置的快捷食物{net && '，不限份数'}
      </label>}
      {tasks && !running && receipt && <TaskLoot receipt={receipt}/>}
      {tasks && running && survey && survey.total > 0 && <progress className="w-full h-2" value={survey.done + survey.skipped} max={survey.total}/>}
      {map && pos && box && <svg aria-label="全岛可行走区域" className={"w-full bg-[#19384a] rounded-xl " + (tasks ? "h-[43vh]" : "h-[55vh] cursor-crosshair")}
        viewBox={box.join(' ')} style={{ overflow: 'hidden' }}
        onWheel={e => {
          const matrix = e.currentTarget.getScreenCTM();
          if (!matrix) return;
          const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
          const scale = e.deltaY > 0 ? 1.4 : 1 / 1.4;
          if (box[2]*scale >= map.bounds[2]-.01) return setZoom(undefined);
          if (box[2]*scale < 8) return;
          const x = Math.min(box[0]+box[2], Math.max(box[0], p.x));
          const y = Math.min(box[1]+box[3], Math.max(box[1], p.y));
          setZoom([x+(box[0]-x)*scale, y+(box[1]-y)*scale, box[2]*scale, box[3]*scale]);
        }}
        onClick={e => {
          const matrix = e.currentTarget.getScreenCTM();
          if (!matrix) return;
          const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
          select([p.x, -p.y]);
        }}>
        <path d={map.river} fill="#339dc5"/>
        <path d={map.mixed} fill="#52bab0"/>
        <path d={map.bank} fill="#dbb982"/>
        <path d={map.unverified} fill="#8597a3"/>
        <path d={map.land} fill="#98d5ba" stroke="#98d5ba" strokeWidth=".035"/>
        {centered && map.shoreLand && <>
          <path d={map.shoreWater} fill="#339dc5"/>
          <path d={map.shoreLand} fill="#98d5ba"/>
        </>}
        <path d={map.bridge} fill="#996335"/>
        <path d={map.ramp} fill="#9068ac"/>
        <path d={map.objects} fill="#478675"/>
        {tasks && stars?.points.map(([x,z],i) => <circle key={'star'+i} cx={x} cy={-z}
          r={Math.max(.36,box[2]/140)} stroke="white" strokeWidth={Math.max(.08,box[2]/650)} fill="#c2410c"/>)}
        {tasks && selected.map((p,i) => <circle key={p.kind + ':' + p.id + ':' + i} cx={p.pos[0]} cy={-p.pos[1]}
          r={Math.max(.28, box[2]/175)} stroke="white" strokeWidth={Math.max(.06, box[2]/720)}
          fill={activities.find(a => a.key === p.kind)?.color}/>)}
        {trip && <>
          <polyline points={trip.route.map(xy).join(' ')} fill="none" stroke="#235ace" strokeWidth={Math.max(.16,box[2]/260)}/>
          {trip.jumps.map(i => <polyline key={i} points={trip.route.slice(i,i+2).map(xy).join(' ')} stroke="#ff9e28" strokeWidth={Math.max(.22,box[2]/180)}/>)}
          <circle cx={trip.route[trip.route.length-1][0]} cy={-trip.route[trip.route.length-1][1]} r={Math.max(.32,box[2]/95)} fill="#ef5943" stroke="white" strokeWidth={Math.max(.09,box[2]/330)}/>
        </>}
        <circle cx={pos[0]} cy={-pos[1]} r={Math.max(.32,box[2]/95)} fill="#235ace" stroke="white" strokeWidth={Math.max(.1,box[2]/330)}/>
      </svg>}
      {tasks && (solo === 'uproot' || solo === 'harvest') && survey?.uprooted && <div className="text-sm">
        {Object.entries(survey.uprooted).map(([name, n]) => <span key={name} className="mr-3">{name} × {n}</span>)}
      </div>}
      <div className="text-xs text-text-muted">{tasks && mixed ? '混合任务按目标优先级与距离分配，自动切换工具。持续处理可用目标，不限运行时间。' : tasks && solo === 'shore' ? '青绿色点为赶海生物。自动装备赶海夹，等岩底生物探头，追赶快速目标。遇到隐藏的正直爱洁蟹会先拾取覆盖它的贝壳或珊瑚枝。暂时跳过螯龙虾。' : tasks && solo === 'fish' ? '青点为鱼影。钓鱼期间暂停常驻辅助，结束后按原设置恢复。自动选择岸边、装备鱼竿，确认鱼影后抛竿和收线。连续 5 个目标未钓获后停止接新目标。' : tasks && net ? (solo === 'star' ? '橙点为飞流星，跳过已拆开的飞流星。' : '紫点为最近虫位。') + '每次尝试后更新。自动装备捕虫网。' : tasks && solo === 'harvest' ? '粉色点为花田内的目标。至少 3 株相连才算花田。长按可能顺带采到野花、杂草和掉落物。铲花明细保存在 logs/flower-uproot.csv。' : tasks && solo === 'uproot' ? '玫红点为普通花田内的变异花株和花苞。跳过变异花田、零散花株和品种不明的花田。记录保存在 logs/flower-uproot.csv。' : tasks && solo === 'farm' ? '绿色点为待浇幼苗，跳过空地、枯苗、成熟作物和已有水珠的格子。浇田单独执行。' : tasks && solo ? '蓝点为角色，浅蓝点为待浇花株。到达好友星球后刷新地图，自动助浇。跳过已有水珠及不足 3 株的零散花株。' : tasks ? '蓝点为角色，彩点为待执行目标。可混编采集、砍树、挖土包、挖矿和扫雪堆。使用工具会消耗体力。砍树期间暂停常驻辅助，每棵树砍完后集中拾取。' : '滚轮缩放，点击「全岛」复位。蓝点为角色，红点为终点，橙线为跳跃。'}请在室外关闭游戏菜单，暂停其他任务。切出游戏或按 F8 即停止。</div>
    </div>
    </div>
    <footer className="flex items-center justify-between gap-3 px-5 py-3 border-t border-border bg-bg-elevated">
      <div className="text-sm" role="status">{status}
        {!map && survey && <span>　上次确认完成 {survey.done}，跳过 {survey.skipped}</span>}
      </div>
      <div className="shrink-0">{running
        ? <button className={buttonClass} disabled={stop.current} onClick={requestStop}>{stop.current ? '停止中…' : '停止任务'}</button>
        : tasks ? <button className={primaryClass} disabled={locked || !selected.length || (survey?.missingTrees && keys.includes('chop'))}
            onClick={() => void start()}>{solo === 'shore' ? '开始赶海' : solo === 'fish' ? '开始钓鱼' : solo === 'star' ? '开始捕获飞流星' : solo === 'insect' ? '开始捕虫' : solo === 'harvest' ? '开始采花' : solo === 'uproot' ? '开始铲花' : solo === 'farm' ? '开始浇田' : solo ? '开始浇花' : mixed ? '开始混合任务' : '开始任务'} · {selected.length} {solo === 'fish' ? '个鱼影' : solo === 'star' ? '颗' : (solo === 'shore' || solo === 'insect') ? '只' : solo === 'farm' ? '格' : solo ? '株' : '处'}</button>
        : <button className={primaryClass} disabled={locked || !trip} onClick={go}>开始寻路</button>}</div>
    </footer>
  </section>;
}

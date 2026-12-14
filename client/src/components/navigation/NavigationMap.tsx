import { activities, usesFood, executeFlow, progress, toggleActivity, soloTask, type Activity, type Survey } from "./islandFlow";
import { useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { useTranslation } from 'react-i18next';

const buttonClass = 'mp-btn mp-btn-sm';
const primaryClass = 'mp-btn mp-btn-primary';

type Point = [number, number];
type Radar = { center: Point; land: string; river: string; objects: string; bounds: number[] };
type Watch = { points: Point[]; caught: number; limit: number; radius: number; attempts: number; last: string; ticket?: string; pos: Point };
type Trip = { route: Point[]; jumps: number[]; distance: number; ticket: string };
// The host owns a single reader. Close it after any outstanding step
// and before a newly mounted page opens its own map.
let idle = Promise.resolve();
function call<T>(action: string, point?: Point, ticket?: string) {
  const result = idle.then(() => invoke<T>('memory_navigation', { action, point, ticket }));
  idle = result.then(() => {}, () => {});
  return result;
}
const xy = ([x, z]: Point) => x + ',' + (-z);

export default function NavigationMap() {
  const { t } = useTranslation();
  const [allowFood, setAllowFood] = useState(false);
  const [tasks, setTasks] = useState(false);
  const [keys, setKeys] = useState<Activity[]>(['pickup', 'chop']);
  const [survey, setSurvey] = useState<Survey>();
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
  const net = solo === 'shore' || solo === 'fish' || solo === 'star' || solo === 'insect';
  const selected = survey?.points.filter(p => keys.includes(p.kind)) ?? [];
  const [map, setMap] = useState<Radar>();
  const [zoom, setZoom] = useState<number[]>();
  const box = zoom ?? map?.bounds;
  const [trip, setTrip] = useState<Trip>();
  const [pos, setPos] = useState<Point>();
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState('正在读取岛屿地图…');
  const fail = (e: unknown) => { setTrip(undefined); setStatus(String(e)); };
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
  async function scan(water: ReturnType<typeof soloTask>) {
    const s = await call<Survey>('survey', undefined, water);
    setSurvey(s); setPos(s.pos);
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
      setStatus(s.total ? `发现 ${s.beds} 片待浇花田，共 ${s.total} 株` : '没有待浇的连片花田');
      return;
    }
    setStatus(s.missingTrees ? '树木状态未载入，请刷新地图。仍可单独采集。' : '勾选任务后，将从当前位置按路线成本逐点执行。');
  }
  function toggle(key: Activity) {
    const next = toggleActivity(keys, key);
    setKeys(next);
    setAllowFood(false);
    if (soloTask(next) === solo) return;
    setBusy(true); setSurvey(undefined); setStatus('正在扫描任务目标…');
    void scan(soloTask(next)).catch(fail).finally(() => setBusy(false));
  }
  function mode(enabled: boolean) {
    setAllowFood(false);
    setTasks(enabled); setTrip(undefined);
    if (!enabled) { disableWatch(); setStatus('点击绿地选点，滚轮缩放。'); return; }
    setBusy(true); setStatus('读取全岛资源…'); setSurvey(undefined);
    void scan(solo).catch(fail).finally(() => setBusy(false));
  }
  async function start() {
    if (busy || servicing.current || !selected.length) return;
    stop.current = false;
    setBusy(true); setRunning(true); setStatus('正在刷新资源，请保持游戏前台…');
    try {
      await executeFlow(keys, (action, ticket) => call<Survey>(action, undefined, ticket), s => {
        setSurvey(s); setPos(s.pos); setStatus(progress(s));
      }, () => stop.current, allowFood, () => serviceWatch());
      if (stop.current) setStatus('已停止，可重新扫描剩余目标。');
    } catch (e) { disableWatch(); fail(e); }
    finally {
      setAllowFood(false);
      if (!disposed.current) await call('stop').catch(() => {});
      setRunning(false); setBusy(false);
    }
  }
  function refresh() {
    disableWatch();
    setSurvey(undefined);
    setTrip(undefined); setBusy(true); setMap(undefined); setStatus('正在读取岛屿地图…');
    void call<Radar>('map').then(async m => {
      setMap(m); setZoom(undefined); setPos(m.center); setStatus('点击绿地选点，滚轮缩放，蓝色水域为河流。');
      if (tasks && !disposed.current) await scan(solo);
    }).catch(fail).finally(() => setBusy(false));
  }
  useEffect(() => {
    disposed.current = false;
    const timer = setTimeout(refresh, 0);
    return () => { enabled.current = false; disposed.current = true; stop.current = true; clearTimeout(timer); void call('close').catch(() => {}); };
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
    setBusy(true); setStatus('请切回游戏，保持前台。按 F8 停止。');
    void call<{ pos: Point; gap: number }>('go', undefined, trip.ticket).then(r => {
      setPos(r.pos); setStatus('已到达 · 距终点 ' + r.gap.toFixed(2) + ' 米');
    }).catch(fail).finally(() => { setTrip(undefined); setBusy(false); });
  }
  const locked = busy || catching;
  return <section className="flex flex-1 min-h-0 flex-col text-text-primary" aria-labelledby="navigation-title">
    <header className="px-5 py-4 border-b border-border flex items-center justify-between gap-3">
      <h1 id="navigation-title" className="text-lg font-semibold">{t('islandNavigation.title')}</h1>
      <div className="flex flex-wrap gap-2"><button className={buttonClass} disabled={!zoom} onClick={() => setZoom(undefined)}>全岛</button><button className={buttonClass} disabled={locked} onClick={refresh}>刷新地图</button>
      </div>
    </header>
    <div className="flex-1 overflow-y-auto min-h-0 p-5">

    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <button className={tasks ? buttonClass : primaryClass} disabled={locked || !map} aria-pressed={!tasks} onClick={() => mode(false)}>单点寻路</button>
        <button className={tasks ? primaryClass : buttonClass} disabled={locked || !map} aria-pressed={tasks} onClick={() => mode(true)}>全岛任务</button>
        {tasks && <button className={buttonClass + ' ml-auto'} disabled={locked || !map} onClick={() => mode(true)}>重扫资源</button>}
      </div>
      {tasks && <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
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
              {soloTask([a.key]) === solo ? (survey?.points.filter(p => p.kind === a.key).length ?? '…') : null}</>}
          </span><span className="block text-xs text-text-muted">{a.detail}</span></span>
        </label>)}
      </div>}
      {tasks && watching && <div role="status" className="text-sm rounded-lg bg-accent/10 px-3 py-2">
        <strong>{catching ? '正在优先捕获飞流星' : !stars ? (running ? '当前动作结束后启动监测' : '正在启动雷达…') : stars.caught >= stars.limit ? '今日已完成 · 下次重置后自动恢复' : '飞流星监测中'}</strong>
        {stars && `　今日已捕获 ${stars.caught} / ${stars.limit} 颗　今日尝试 ${stars.attempts} 次　${stars.last}`}
        <div className="text-xs text-text-muted">监测角色周围 {stars?.radius ?? 15} 米内的飞流星，橙点表示目标。每天北京时间 6 点重置。发现后暂停当前任务，尝试捕获后继续。监测期间请保持游戏在室外，优先捕获不自动进食。离开全岛任务或刷新地图会关闭监测。</div>
      </div>}
      {tasks && usesFood(keys) && <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={allowFood} disabled={locked} onChange={e => setAllowFood(e.target.checked)} />
        自动进食 · 仅本轮{solo && !net ? '耐力不足时' : '饥饿值为零时'}使用已配置的快捷食物{net && '，最多 2 份'}
      </label>}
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
        <path d={map.land} fill="#98d5ba" stroke="#98d5ba" strokeWidth=".035"/>
        <path d={map.objects} fill="#478675"/>
        {tasks && stars?.points.map(([x,z],i) => <circle key={'star'+i} cx={x} cy={-z}
          r={Math.max(.36,box[2]/140)} stroke="white" strokeWidth={Math.max(.08,box[2]/650)} fill="#c2410c"/>)}
        {tasks && selected.map(p => <circle key={p.kind + ':' + p.pos.join(',')} cx={p.pos[0]} cy={-p.pos[1]}
          r={Math.max(.28, box[2]/175)} stroke="white" strokeWidth={Math.max(.06, box[2]/720)}
          fill={activities.find(a => a.key === p.kind)?.color}/>)}
        {trip && <>
          <polyline points={trip.route.map(xy).join(' ')} fill="none" stroke="#235ace" strokeWidth={Math.max(.16,box[2]/260)}/>
          {trip.jumps.map(i => <polyline key={i} points={trip.route.slice(i,i+2).map(xy).join(' ')} stroke="#ff9e28" strokeWidth={Math.max(.22,box[2]/180)}/>)}
          <circle cx={trip.route[trip.route.length-1][0]} cy={-trip.route[trip.route.length-1][1]} r={Math.max(.32,box[2]/95)} fill="#ef5943" stroke="white" strokeWidth={Math.max(.09,box[2]/330)}/>
        </>}
        <circle cx={pos[0]} cy={-pos[1]} r={Math.max(.32,box[2]/95)} fill="#235ace" stroke="white" strokeWidth={Math.max(.1,box[2]/330)}/>
      </svg>}
      <div className="text-xs text-text-muted">{tasks && solo === 'shore' ? '青绿色点为赶海生物。自动装备赶海夹，等岩底生物探头，追赶快速目标。遇到隐藏的正直爱洁蟹会先拾取覆盖它的贝壳或珊瑚枝。暂时跳过螯龙虾。每轮最多尝试 30 个目标，10 分钟后停止接新目标。' : tasks && solo === 'fish' ? '青点为鱼影。自动选择岸边、装备鱼竿，确认鱼影后抛竿和收线。每轮最多尝试 30 个目标，满 10 分钟或连续 5 个目标未钓获后停止接新目标。' : tasks && net ? (solo === 'star' ? '橙点为飞流星，跳过已拆开的飞流星。' : '紫点为最近虫位。') + '每次尝试后更新。自动装备捕虫网，每轮最多尝试 30 个目标，10 分钟后不再追踪新目标。' : tasks && solo === 'farm' ? '绿色点为待浇幼苗，跳过空地、枯苗、成熟作物和已有水珠的格子。浇田单独执行。' : tasks && solo ? '蓝点为角色，浅蓝点为待浇花株。到达好友星球后刷新地图，自动助浇。跳过已有水珠及不足 3 株的零散花株。' : tasks ? '蓝点为角色，彩点为待执行目标。可混编采集、砍树、挖土包、挖矿和扫雪堆。使用工具会消耗体力。' : '滚轮缩放，点击「全岛」复位。蓝点为角色，红点为终点，橙线为跳跃。'}请在室外关闭游戏菜单，暂停其他任务。切出游戏或按 F8 即停止。</div>
    </div>
    </div>
    <footer className="flex items-center justify-between gap-3 px-5 py-3 border-t border-border bg-bg-elevated">
      <div className="text-sm" role="status">{status}</div>
      <div className="shrink-0">{tasks ? running
        ? <button className={buttonClass} onClick={() => { stop.current = true; disableWatch(); setStatus('已请求停止，F8 可立即中断'); }}>停止任务</button>
        : <button className={primaryClass} disabled={locked || !selected.length || (survey?.missingTrees && keys.includes('chop'))}
            onClick={() => void start()}>{solo === 'shore' ? '开始赶海' : solo === 'fish' ? '开始钓鱼' : solo === 'star' ? '开始捕获飞流星' : solo === 'insect' ? '开始捕虫' : solo === 'farm' ? '开始浇田' : solo ? '开始浇花' : '开始任务'} · {selected.length} {solo === 'fish' ? '个鱼影' : solo === 'star' ? '颗' : (solo === 'shore' || solo === 'insect') ? '只' : solo === 'farm' ? '格' : solo ? '株' : '处'}</button>
        : <button className={primaryClass} disabled={locked || !trip} onClick={go}>开始寻路</button>}</div>
    </footer>
  </section>;
}

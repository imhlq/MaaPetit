import { activities, executeFlow, progress, toggleActivity, wateringTask, type Activity, type Survey } from "./islandFlow";
import { useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { useTranslation } from 'react-i18next';

const buttonClass = 'mp-btn mp-btn-sm';
const primaryClass = 'mp-btn mp-btn-primary';

type Point = [number, number];
type Radar = { center: Point; land: string; river: string; objects: string; bounds: number[] };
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
  const watering = wateringTask(keys);
  const selected = survey?.points.filter(p => keys.includes(p.kind)) ?? [];
  const [map, setMap] = useState<Radar>();
  const [zoom, setZoom] = useState<number[]>();
  const box = zoom ?? map?.bounds;
  const [trip, setTrip] = useState<Trip>();
  const [pos, setPos] = useState<Point>();
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState('正在读取岛屿地图…');
  const fail = (e: unknown) => { setTrip(undefined); setStatus(String(e)); };
  async function scan(water: ReturnType<typeof wateringTask>) {
    const s = await call<Survey>('survey', undefined, water);
    setSurvey(s); setPos(s.pos);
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
    if (wateringTask(next) === watering) return;
    setBusy(true); setSurvey(undefined); setStatus('正在扫描任务目标…');
    void scan(wateringTask(next)).catch(fail).finally(() => setBusy(false));
  }
  function mode(enabled: boolean) {
    setAllowFood(false);
    setTasks(enabled); setTrip(undefined);
    if (!enabled) { setStatus('点击绿地选点，滚轮缩放。'); return; }
    setBusy(true); setStatus('读取全岛资源…'); setSurvey(undefined);
    void scan(watering).catch(fail).finally(() => setBusy(false));
  }
  async function start() {
    if (busy || !selected.length) return;
    stop.current = false;
    setBusy(true); setRunning(true); setStatus('正在刷新资源，请保持游戏前台…');
    try {
      await executeFlow(keys, (action, ticket) => call<Survey>(action, undefined, ticket), s => {
        setSurvey(s); setPos(s.pos); setStatus(progress(s));
      }, () => stop.current, allowFood);
      if (stop.current) setStatus('已停止，可重新扫描剩余目标。');
    } catch (e) { fail(e); }
    finally {
      setAllowFood(false);
      if (!disposed.current) await call('stop').catch(() => {});
      setRunning(false); setBusy(false);
    }
  }
  function refresh() {
    setSurvey(undefined);
    setTrip(undefined); setBusy(true); setMap(undefined); setStatus('正在读取岛屿地图…');
    void call<Radar>('map').then(async m => {
      setMap(m); setZoom(undefined); setPos(m.center); setStatus('点击绿地选点，滚轮缩放，蓝色水域为河流。');
      if (tasks && !disposed.current) await scan(watering);
    }).catch(fail).finally(() => setBusy(false));
  }
  useEffect(() => {
    disposed.current = false;
    const timer = setTimeout(refresh, 0);
    return () => { disposed.current = true; stop.current = true; clearTimeout(timer); void call('close').catch(() => {}); };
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
  return <section className="flex flex-1 min-h-0 flex-col text-text-primary" aria-labelledby="navigation-title">
    <header className="px-5 py-4 border-b border-border flex items-center justify-between gap-3">
      <h1 id="navigation-title" className="text-lg font-semibold">{t('islandNavigation.title')}</h1>
      <div className="flex flex-wrap gap-2"><button className={buttonClass} disabled={!zoom} onClick={() => setZoom(undefined)}>全岛</button><button className={buttonClass} disabled={busy} onClick={refresh}>刷新地图</button>
      </div>
    </header>
    <div className="flex-1 overflow-y-auto min-h-0 p-5">

    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <button className={tasks ? buttonClass : primaryClass} disabled={busy || !map} aria-pressed={!tasks} onClick={() => mode(false)}>单点寻路</button>
        <button className={tasks ? primaryClass : buttonClass} disabled={busy || !map} aria-pressed={tasks} onClick={() => mode(true)}>全岛任务</button>
        {tasks && <button className={buttonClass + ' ml-auto'} disabled={busy || !map} onClick={() => mode(true)}>重扫资源</button>}
      </div>
      {tasks && <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
        {activities.map(a => <label key={a.key} className={'flex items-center gap-2 p-2 rounded-lg border border-border ' +
          (!a.enabled ? 'opacity-50' : keys.includes(a.key) ? 'bg-accent/10 border-accent/60 cursor-pointer' : 'cursor-pointer')}>
          <input type="checkbox" aria-label={a.name} checked={keys.includes(a.key)} disabled={!a.enabled || busy}
            onChange={() => toggle(a.key)}/>
          <span><span className="flex items-center gap-1.5 font-medium">{a.name}
            {a.enabled && <><span className="rounded-full w-2 h-2" style={{ background: a.color }}/>
              {wateringTask([a.key]) === watering ? (survey?.points.filter(p => p.kind === a.key).length ?? '…') : null}</>}
          </span><span className="block text-xs text-text-muted">{a.detail}</span></span>
        </label>)}
      </div>}
      {tasks && (watering || keys.includes('chop')) && <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={allowFood} disabled={busy} onChange={e => setAllowFood(e.target.checked)} />
        自动进食 · 仅本轮{watering ? '耐力不足时' : '饥饿值为零时'}使用已配置的快捷食物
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
      <div className="text-xs text-text-muted">{tasks && watering === 'farm' ? '绿色点为待浇幼苗，跳过空地、枯苗、成熟作物和已有水珠的格子。浇田单独执行。' : tasks && watering ? '蓝点为角色，浅蓝点为待浇花株。到达好友星球后刷新地图，自动助浇。跳过已有水珠及不足 3 株的零散花株。' : tasks ? '蓝点为角色，彩点为待执行目标。砍树消耗体力。' : '滚轮缩放，点击「全岛」复位。蓝点为角色，红点为终点，橙线为跳跃。'}请在室外关闭游戏菜单，暂停其他任务。切出游戏或按 F8 即停止。</div>
    </div>
    </div>
    <footer className="flex items-center justify-between gap-3 px-5 py-3 border-t border-border bg-bg-elevated">
      <div className="text-sm" role="status">{status}</div>
      <div className="shrink-0">{tasks ? running
        ? <button className={buttonClass} onClick={() => { stop.current = true; setStatus('已请求停止，F8 可立即中断'); }}>停止任务</button>
        : <button className={primaryClass} disabled={busy || !selected.length || (survey?.missingTrees && keys.includes('chop'))}
            onClick={() => void start()}>{watering === 'farm' ? '开始浇田' : watering ? '开始浇花' : '开始任务'} · {selected.length} {watering === 'farm' ? '格' : watering ? '株' : '处'}</button>
        : <button className={primaryClass} disabled={busy || !trip} onClick={go}>开始寻路</button>}</div>
    </footer>
  </section>;
}

import { activities, type TaskReceipt } from './islandFlow';

const signed = (n: number) => n > 0 ? '+' + n : String(n);

export function TaskLoot({ receipt }: { receipt: TaskReceipt }) {
  const { totals, verified, points, unverified, file } = receipt;
  const names = new Map(totals.map(t => [String(t.id), t.name]));
  const changed = totals.filter(t => t.recorded !== t.count);
  const gains = totals.filter(t => t.count > 0);
  const costs = totals.filter(t => t.count < 0);
  const describe = (rows: typeof totals) => rows.map(t => t.name + ' ' + signed(t.count)).join('、');
  return <section className="rounded-lg border border-border p-3 space-y-2 text-sm" aria-label="任务收获">
    <div className="flex flex-wrap items-center gap-3">
      <strong>任务收获</strong>
      <span className="text-xs text-text-muted">{verified
        ? changed.length ? changed.length + ' 种物品有差异，已按背包净变化修正' : '逐点合计与背包净变化一致'
        : '缺少起始或结束背包，以下仅为逐点记录'}</span>
      {unverified > 0 && <span className="text-xs">{unverified} 次交互未能单独核对</span>}
    </div>
    <p>{gains.length ? describe(gains) : verified ? '背包没有净增加' : '暂无可确认的收获'}</p>
    {costs.length > 0 && <p className="text-text-muted">净减少　{describe(costs)}</p>}
    <details>
      <summary className="cursor-pointer">背包对账与逐点明细（{points.length} 次交互）</summary>
      <div className="max-h-64 overflow-auto mt-2 text-xs tabular-nums">
        <table className="w-full text-right"><thead><tr>
          <th className="text-left">物品</th><th>任务前</th><th>任务后</th><th>逐点合计</th><th>最终变化</th>
        </tr></thead><tbody>
          {totals.map(t => <tr key={t.id} className={t.count !== t.recorded ? 'text-accent' : ''}>
            <td className="text-left">{t.name}</td><td>{t.before ?? '—'}</td><td>{t.after ?? '—'}</td>
            <td>{signed(t.recorded)}</td><td>{signed(t.count)}</td>
          </tr>)}
        </tbody></table>
        <ol className="mt-2 divide-y divide-border">
          {points.map((p, i) => <li key={i} className="py-1">
            {i+1}. {activities.find(a => a.key === p.kind)?.name ?? p.kind} · {p.name}
            {p.cleanup ? '（补拾）' : ''} ({p.xyz[0]}, {p.xyz[2]})　
            {p.changes === null ? '未确认' : Object.entries(p.changes).map(([id,n]) =>
              (names.get(id) ?? '#' + id) + ' ' + signed(n)).join('、') || '无变化'}
          </li>)}
        </ol>
      </div>
    </details>
    <div className="text-xs text-text-muted select-text break-all">{file ? '已保存至 ' + file : '记录写入失败，仅本次可见'}</div>
  </section>;
}

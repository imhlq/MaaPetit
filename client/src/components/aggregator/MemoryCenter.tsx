import { useEffect, useRef, useState } from 'react';
import { aggregatorMutate, getAggregatorClientToken, getAggregatorIdentity, getAggregatorIdentityStore, setAggregatorOwnerToken } from '@/services/aggregatorService';
import { readPublication, readMarket, readIndoorShop, type Publication } from '@/services/petitMemory';
import { useAccountStateStore } from '@/stores/accountStateStore';
import { syncCollection } from '@/stores/collectionStore';
import { AggregatorDialog, buttonClass, primaryClass } from './AggregatorDialog';
import { IdentityFields, IdentitySwitcher } from './AggregatorForms';
import { extractOwnerEntriesFromMutationResponse, validateIdentityInput } from './aggregatorUtils';
import { assertFresh, dispatch, labels, ledgerKey, lineId, phase, preview, quoteId, type Phase } from './memoryPublish';

const account = () => useAccountStateStore.getState();
function binding() {
  const { data } = account();
  return JSON.stringify([data?.account_key, data?.uid]);
}
const lock = 'maapetit.memory.publish';
export function MemoryCenter({ onClose, refresh }: { onClose: () => void; refresh: () => void }) {
  const [identity, change] = useState(getAggregatorIdentity);
  const [{ profiles, defaultId }] = useState(getAggregatorIdentityStore);
  const [snapshot, setSnapshot] = useState<ReturnType<typeof preview> & { role: string; at: number; data: Publication }>();
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [states, setStates] = useState<Record<string, Phase>>({});
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [confirmed, confirm] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [review, setReview] = useState('');
  const started = useRef(false);
  const update = (key: string, state: Phase) => setStates(old => ({ ...old, [key]: state }));
  useEffect(() => {
    let current = true;
    setKeys({}); setStates({}); confirm(false); setReview('');
    void Promise.all((snapshot?.lines ?? []).map(async r => {
      const key = await ledgerKey(identity.starCode, r);
      return [lineId(r), key, phase(key)] as const;
    })).then(list => {
      if (!current) return;
      setKeys(Object.fromEntries(list.map(([id, key]) => [id, key])));
      setStates(Object.fromEntries(list.map(([, key, state]) => [key, state])));
    }).catch(() => setError('无法访问本地发布记录，已停止提交'));
    return () => { current = false; };
  }, [snapshot, identity]);
  async function sync() {
    confirm(false);
    setBusy('同步中…'); setError(''); setSnapshot(undefined);
    try {
      await account().refresh();
      const role = binding();
      const data = await readPublication();
      await account().refresh();
      if (binding() !== role) throw Error();
      const at = Date.now();
      setSnapshot({ ...preview(data, at), data, role, at });
    } catch (cause) {
      const hints: Record<string,string> = {
        version: '游戏版本尚未适配', catalog: '游戏目录版本不一致，请更新读取器目录',
        game: '请启动一个游戏客户端', access: '无法以当前权限读取游戏',
        budget: '已达到读取上限，请回到游戏后重试', timeout: '读取超时，请重新同步',
        changed: '场景或时段已切换，请重新同步',
      };
      setError(hints[String(cause)] || '同步失败，请确认本星场景和读取器版本后重试。');
    }
    finally { setBusy(''); }
  }
  useEffect(() => { if (!started.current) { started.current = true; void sync(); } }, []);
  const rows = snapshot?.lines ?? [];
  const selected = rows.filter(r => !excluded.has(lineId(r)) && ['pending', 'failed'].includes(states[keys[lineId(r)]]));
  async function publish() {
    if (!snapshot || !confirmed || !selected.length || busy) return;
    setBusy('复核并发布…'); setError('');
    try {
      await navigator.locks.request(lock, async () => {
        const valid = () => snapshot.role === binding() && !account().error &&
          (!identity.authorUid || !account().data?.uid || identity.authorUid === account().data?.uid);
        const verify = async (batch: typeof selected) => {
          await account().refresh();
          if (!valid()) return false;
          // Recheck only the outgoing batch. A missing price cannot force
          // rediscovery (and a new session) while submitting a valid shop.
          const fresh = batch[0].endpoint === 'shop_items'
            ? { shop: await readIndoorShop() } : { market: await readMarket() };
          const expected = (snapshot.data.market?.quotes.length
            ? quoteId(snapshot.data.market.quotes) : '');
          const current = preview(fresh, Date.now(), expected);
          assertFresh(batch, current.lines);
          return valid() && (!snapshot.verifiedHome || current.verifiedHome);
        };
        await dispatch(selected, identity, getAggregatorClientToken(), verify, aggregatorMutate,
          (endpoint, result) => {
            for (const entry of extractOwnerEntriesFromMutationResponse(result))
              setAggregatorOwnerToken(endpoint, entry.id, entry.ownerToken);
          }, update);
        for (const row of selected) {
          const key = keys[lineId(row)];
          update(key, phase(key));
        }
      });
      refresh();
    } catch { setError('已停止提交。请核对账号、星球、时段和库存后重新同步，并检查各项发布记录。'); }
    finally { setBusy(''); confirm(false); }
  }
  async function reconcile(key: string, found: boolean) {
    setBusy('核对中…');
    try {
      await navigator.locks.request(lock, () => {
        if (phase(key) !== 'unknown') throw Error();
        localStorage.setItem(key, found ? 'success' : 'failed');
        update(key, phase(key)); setReview(''); confirm(false);
      });
    } catch { setError('发布记录已变更，请重新同步'); }
    finally { setBusy(''); }
  }
  return <AggregatorDialog title="本星发布中心" busy={!!busy} onClose={onClose} width={680}
    footer={<>
      <button className={buttonClass} disabled={!!busy} onClick={sync}>重新同步</button>
      <button className={buttonClass} disabled={!!busy} onClick={onClose}>关闭</button>
      <button className={primaryClass} disabled={!!busy || !confirmed || !selected.length || !!validateIdentityInput({ ...identity, requireStarCode: true })}
        onClick={publish}>{busy || '发布所选 ' + selected.length + ' 项'}</button>
    </>}>
    <fieldset className="space-y-3 text-sm" disabled={!!busy}>
      <IdentitySwitcher profiles={profiles} defaultId={defaultId} value={identity} onSelect={change} />
      <IdentityFields value={identity} onChange={change} />
      {validateIdentityInput({ ...identity, requireStarCode: true }) &&
        <p role="status" className="text-xs text-text-secondary">请填写有效的本星星球码，UID 可留空，填写时需为 9 位数字。</p>}
      <div className="flex items-center justify-between text-xs text-text-secondary">
        {snapshot ? new Date(snapshot.at).toLocaleTimeString() + ' · 提交前自动复核' : busy}
        <button className={buttonClass} onClick={async () => {
          setBusy('同步图鉴…');
          try { const data = await syncCollection(); setError('图鉴已同步，共解锁 ' + data.members.filter(m => m.unlocked).length + ' 项'); }
          catch { setError('图鉴未同步，其他预览不受影响'); } finally { setBusy(''); }
        }}>同步四页图鉴</button>
      </div>
      {(['vegetable_prices', 'shop_items'] as const).map(endpoint => {
        const group = rows.filter(r => r.endpoint === endpoint);
        if (!group.length) return null;
        return <section key={endpoint} className="rounded-lg border border-border p-3 space-y-2">
          <h3 className="font-semibold">{endpoint === 'shop_items' ? '格连商店（内部） · 每日 06:00' : '本星菜价 · 12:00 / 20:00'}</h3>
          <div className="grid grid-cols-2 gap-2">
            {group.map(row => {
              const id = lineId(row), key = keys[id], state = states[key];
              const enabled = state === 'pending' || state === 'failed';
              return <div key={id} className="flex flex-wrap gap-1 items-center">
                <label className="flex gap-2 items-center">
                  <input type="checkbox" disabled={!enabled} checked={!!enabled && !excluded.has(id)}
                    onChange={() => { const next = new Set(excluded); if (!next.delete(id)) next.add(id); setExcluded(next); }} />
                  {row.name}{row.price && ' · ' + row.price}
                </label>
                <span className="text-xs text-text-secondary">{labels[state]}</span>
                {state === 'unknown' && <button className={buttonClass} onClick={() => setReview(key)}>核对</button>}
                {review && review === key && <div className="text-xs">请先在聚合站核对本期记录，结果不明时请勿重试。
                  <button className={buttonClass} onClick={() => reconcile(key, true)}>已查到</button>
                  <button className={buttonClass} onClick={() => reconcile(key, false)}>确认未发布</button>
                </div>}
              </div>;
            })}
          </div>
        </section>;
      })}
      {snapshot && <p className="text-xs text-text-secondary">
        {snapshot.verifiedHome ? '已匹配本星建筑指纹 · 请核对角色和星球码' :
          rows.length ? '无本星指纹 · 请手动核实本星及角色' : '没有通过校验的商品或菜价，请检查场景和本星指纹'}
      </p>}
      {snapshot?.notes.map(note => <p key={note} className="text-xs text-text-secondary">{note}</p>)}
      {!!rows.length && <label className="flex items-center gap-2">
        <input type="checkbox" checked={confirmed} onChange={e => confirm(e.target.checked)} />
        我已确认当前在本星，发布身份与游戏角色一致，无计数商品仍可购买
      </label>}
      {error && <p role="status">{error}</p>}
    </fieldset>
  </AggregatorDialog>;
}

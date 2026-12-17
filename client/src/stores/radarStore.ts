import { invoke } from '@tauri-apps/api/core';
import { create } from 'zustand';
import { isTauri } from '@/utils/paths';

const required = ['navigation', 'codex', 'cooking', 'market', 'shop', 'publication', 'broadcast'];
type Report = { ready?: boolean; busy?: boolean; protocol?: number; capabilities?: unknown; version?: string };
type RadarState = { ready: boolean; checked: boolean; version?: string };

export const useRadar = create<RadarState>(() => ({ ready: false, checked: false }));
export const useRadarReady = () => useRadar(state => state.ready);

export function compatible(report: Report) {
  const caps = report.capabilities;
  return report.ready === true && report.protocol === 1 && Array.isArray(caps)
    && required.every(name => caps.includes(name));
}

let pending: Promise<void> | undefined;
export function refreshRadar() {
  if (pending) return pending;
  pending = (async () => {
    const report: Report = isTauri() ? await invoke<Report>('petit_radar_status') : {};
    if (report.busy) return;
    const ready = compatible(report);
    useRadar.setState({ checked: true, ready, version: ready ? report.version : undefined });
  })().catch(() => {
    useRadar.setState({ checked: true, ready: false, version: undefined });
  }).finally(() => { pending = undefined; });
  return pending;
}

// One subscription for the whole desktop, including the tray. No game reads.
export function watchRadar() {
  const probe = () => void refreshRadar();
  probe();
  if (!isTauri()) return;
  const timer = window.setInterval(probe, 15000);
  window.addEventListener('focus', probe);
  return () => {
    window.clearInterval(timer);
    window.removeEventListener('focus', probe);
  };
}

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { invoke } from '@tauri-apps/api/core';
import { isTauri } from '../src/utils/paths';
import { compatible, refreshRadar, useRadar } from '../src/stores/radarStore';
import { memoryVersionTitle } from '../src/edition';

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));
vi.mock('../src/utils/paths', () => ({ isTauri: vi.fn(() => true) }));
const ready = { ready: true, version: '1.0.0', protocol: 1,
  capabilities: ['navigation', 'codex', 'cooking', 'market', 'shop', 'publication', 'broadcast'] };

describe('optional radar installation', () => {
  beforeEach(() => {
    useRadar.setState({ ready: false, checked: false, version: undefined });
    vi.mocked(isTauri).mockReturnValue(true);
  });
  afterEach(() => { vi.clearAllMocks(); });

  it('requires a complete compatible service and never probes in the web client', async () => {
    expect(compatible(ready)).toBe(true);
    expect(compatible({...ready, protocol: 2})).toBe(false);
    expect(compatible({...ready, capabilities: ready.capabilities.slice(1)})).toBe(false);
    expect(compatible({...ready, ready: false})).toBe(false);
    vi.mocked(isTauri).mockReturnValue(false);
    await refreshRadar();
    expect(invoke).not.toHaveBeenCalled();
    expect(useRadar.getState()).toMatchObject({ ready: false, checked: true });
    expect(memoryVersionTitle('1', false)).toBe('MaaPetit 1');
  });

  it('coalesces checks, retains a busy session and falls back on disconnect', async () => {
    vi.mocked(invoke).mockResolvedValueOnce(ready).mockResolvedValueOnce({ busy: true })
      .mockRejectedValueOnce(new Error('disconnect')).mockResolvedValueOnce(ready);
    await Promise.all([refreshRadar(), refreshRadar()]);
    expect(invoke).toHaveBeenCalledTimes(1);
    expect(invoke).toHaveBeenCalledWith('petit_radar_status');
    expect(useRadar.getState().ready).toBe(true);
    await refreshRadar();
    expect(useRadar.getState().ready).toBe(true);
    await refreshRadar();
    expect(useRadar.getState()).toMatchObject({ready: false, version: undefined});
    await refreshRadar();
    expect(useRadar.getState().version).toBe('1.0.0');
  });
});

import * as React from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import NavigationMap from '../src/components/navigation/NavigationMap';
import { useRadar } from '../src/stores/radarStore';
import { makeWorkbenchDom } from './stubs/workbenchDom';

const events = vi.hoisted(() => [] as string[]);
const step = vi.hoisted(() => vi.fn(async () => { throw new Error('interrupted'); }));
vi.mock('../src/services/explorationService', () => ({
  reserveDailyWindow: async () => {
    events.push('pause');
    await Promise.resolve();
    return () => events.push('resume');
  },
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('@tauri-apps/api/core', () => ({
  invoke: async (_: string, {action, ticket}: {action: string; ticket?: string}) => {
    events.push(action);
    if (action === 'begin') return {ticket:'first', points:[], pos:[0,0], total:2,done:0,skipped:0};
    if (action === 'step') return step();
    if (action === 'map') return { center:[0,0], bounds:[0,0,100,100] };
    if (action !== 'survey') return {};
    return {
      pos:[0,0], done:0, skipped:0, total:2, points:(ticket || 'chop').split(',').flatMap(kind => [1,2].map(id => ({id,kind,pos:[id,id]}))),
      captureCounts:{known:2, identified:2, locked:1, gold:1, purple:1},
    };
  },
}));

beforeEach(() => {
  events.length = 0;
  useRadar.setState({ checked: true, ready: true });
});

it.each(['scene', 'button'])('handles %s interruption during a pending navigation step', async (mode) => {
  const {document} = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', document);
  vi.stubGlobal('window', document.defaultView);
  const { createRoot } = await import('react-dom/client');
  const root = createRoot(document.body.appendChild(document.createElement('div')) as unknown as HTMLElement);
  const button = (text: string) => document.body.elements('button').find(b => b.textContent.startsWith(text))!;
  let disconnect!: (reason: string) => void;
  step.mockImplementationOnce(() => new Promise<never>((_, reject) => { disconnect = reject; }));
  try {
    await React.act(async () => root.render(React.createElement(NavigationMap)));
    await React.act(async () => { await new Promise(resolve => setTimeout(resolve, 5)); });
    await React.act(async () => button('全岛任务').click());
    events.length = 0;
    await React.act(async () => button('开始任务').click());
    await React.act(async () => useRadar.setState({ready:false}));
    expect(button('停止任务')).toBeDefined();
    expect(button('重新检测')).toBeDefined();
    await React.act(async () => useRadar.setState({ready:true}));
    expect(button('重新检测')).toBeUndefined();
    expect(events).toEqual(['pause','begin','step']);
    if (mode === 'button') {
      await React.act(async () => button('停止任务').click());
      expect(events).toEqual(['pause','begin','step','interrupt']);
      expect(button('停止中')).toBeDefined();
      await React.act(async () => disconnect('已停止导航。'));
      expect(events).toEqual(['pause','begin','step','interrupt','stop','resume']);
      expect(document.body.textContent).toContain('已停止。');
      return;
    }
    await React.act(async () => disconnect('定位中断（scene-changed），请刷新地图'));
    expect(events).toEqual(['pause','begin','step','stop','resume']);
    expect(button('开始任务').getAttribute('disabled')).not.toBeNull();
    expect(document.body.textContent).toContain('上次确认完成');
    await React.act(async () => button('刷新地图').click());
    expect(events.slice(5)).toEqual(['map','survey']);
    expect(button('开始任务').getAttribute('disabled')).toBeNull();
  } finally {
    await React.act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});

it('keeps a food opt-out when switching tasks and displays counts before a run', async () => {
  const {document} = makeWorkbenchDom();
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  vi.stubGlobal('document', document);
  vi.stubGlobal('window', document.defaultView);
  const { createRoot } = await import('react-dom/client');
  const root = createRoot(document.body.appendChild(document.createElement('div')) as unknown as HTMLElement);
  const label = (text: string) => document.body.elements('label').find(l => l.textContent.includes(text))!;
  const input = (text: string) => label(text).elements('input')[0] as unknown as HTMLInputElement;
  async function toggle(text: string) {
    const box = input(text);
    // The test DOM dispatches clicks without the browser's checkbox default action.
    box.type = 'checkbox';
    box.checked = !box.checked;
    await React.act(async () => box.click());
  }
  try {
    await React.act(async () => root.render(React.createElement(NavigationMap)));
    await React.act(async () => { await new Promise(resolve => setTimeout(resolve, 5)); });
    await React.act(async () => document.body.elements('button').find(b => b.textContent === '全岛任务')!.click());
    expect(input('自动进食').checked).toBe(true);
    await toggle('自动进食');
    expect(events).not.toContain('pause');
    events.length = 0;
    await React.act(async () => document.body.elements('button').find(b => b.textContent.startsWith('开始任务'))!.click());
    expect(events).toEqual(['pause', 'begin', 'step', 'stop', 'resume']);
    events.length = 0;
    await toggle('采集');
    await toggle('自动钓鱼');
    expect(input('自动进食').checked).toBe(false);
    expect(input('优先未解锁').checked).toBe(true);
    expect(input('优先高品质').checked).toBe(false);
    expect(label('优先未解锁').textContent).toContain('1');
    expect(label('优先高品质').textContent).toContain('2');
    expect(events).not.toContain('pause');
    events.length = 0;
    await React.act(async () => document.body.elements('button').find(b => b.textContent.startsWith('开始钓鱼'))!.click());
    expect(events).toEqual(['pause', 'begin', 'step', 'stop', 'resume']);
    for (const name of ['自动赶海','自动捕虫','采集']) await toggle(name);
    for (const name of ['自动赶海','自动捕虫','采集','自动钓鱼']) expect(input(name).checked).toBe(true);
    expect(input('砍树').checked).toBe(false);
    expect(input('自动进食').checked).toBe(false);
    expect(input('优先未解锁').checked).toBe(true);
    events.length = 0;
    await React.act(async () => document.body.elements('button').find(b => b.textContent.startsWith('开始混合任务'))!.click());
    expect(events).toEqual(['pause', 'begin', 'step', 'stop', 'resume']);
  } finally {
    await React.act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});

// Local change (2026-11-29): shared bits of the command center (pages/CommandCenterPage.tsx and the
// strip on the chat's home screen, components/Chat/CommandStrip.tsx). Data: /v1/command.
import {
  CloudSun, CalendarDays, Mail, Bell, Cpu, ShieldCheck, Newspaper,
} from 'lucide-react';
import { create } from 'zustand';
import { apiFetch } from './api';
import { useAppStore } from './store';

export type CommandBar = { label: string; value: number; text: string; level: 'ok' | 'warn' | 'bad' };
export type CommandSection = {
  title: string; status: string; headline: string; lines: string[]; reason?: string; count?: number;
  bars?: CommandBar[];   // PC health as bars (2026-11-29)
};
export type CommandItem = {
  id: string; title: string; why?: string; tier: number; days_open: number; nag?: boolean; status?: string;
};
export type CommandState = {
  at: number | null; took: number | null; running: boolean; summary: string;
  top: CommandItem[]; still_open: CommandItem[]; sections: Record<string, CommandSection>;
};

export const COMMAND_TILES: { key: string; icon: typeof Mail; short: string }[] = [
  { key: 'weather', icon: CloudSun, short: 'Weather' }, { key: 'calendar', icon: CalendarDays, short: 'Calendar' },
  { key: 'email', icon: Mail, short: 'Email' }, { key: 'reminders', icon: Bell, short: 'Reminders' },
  // 2026-11-29 (the user): no Scheduled tasks tile (the scout still reads them for the advisor),
  // and news at the top of the right-hand side.
  { key: 'news', icon: Newspaper, short: 'News' }, { key: 'pc', icon: Cpu, short: 'PC' },
  { key: 'jarvis', icon: ShieldCheck, short: 'Jarvis' },
];
export const TIER_NAMES = { 1: 'Urgent', 2: 'Worth time', 3: 'Slow leak' } as Record<number, string>;

export function checkedAgo(at: number | null): string {
  if (!at) return 'not checked yet';
  const m = Math.round((Date.now() / 1000 - at) / 60);
  if (m < 1) return 'just now';
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 24 ? `${h} h ago` : new Date(at * 1000).toLocaleDateString();
}

/** Only advice that is still open (Done / Drop takes it off the screen at once). */
function openOnly(s: CommandState): CommandState {
  const open = (i: CommandItem) => !i.status || i.status === 'open';
  return { ...s, top: s.top.filter(open), still_open: s.still_open.filter(open) };
}

export async function fetchCommandState(fresh = false): Promise<CommandState | null> {
  try {
    const r = await apiFetch(`/v1/command/state${fresh ? '?fresh=1' : ''}`);
    return r.ok ? openOnly((await r.json()) as CommandState) : null;
  } catch {
    return null;
  }
}

export async function markCommandItem(id: string, status: 'done' | 'dropped'): Promise<CommandState | null> {
  const r = await apiFetch('/v1/command/item', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, status }),
  });
  return r.ok ? openOnly((await r.json()) as CommandState) : null;
}

export async function refreshCommand(): Promise<void> {
  await apiFetch('/v1/command/refresh', { method: 'POST' });
}

// ---- shared live data for the home screen (one poll for all its parts) ---------------------------

type CommandFeed = { st: CommandState | null; users: number; set: (s: CommandState) => void };
export const useCommandFeed = create<CommandFeed>((set) => ({ st: null, users: 0, set: (st) => set({ st }) }));
let feedTimer: number | null = null;

async function feedTick(): Promise<void> {
  const s = await fetchCommandState();
  if (s) useCommandFeed.getState().set(s);
  if (feedTimer !== null) feedTimer = window.setTimeout(feedTick, s?.running ? 2500 : 60000);
}

/** Start sharing the command center's data (call from an effect; returns the stop function). */
export function joinCommandFeed(): () => void {
  const f = useCommandFeed.getState();
  useCommandFeed.setState({ users: f.users + 1 });
  if (feedTimer === null) { feedTimer = 0; void feedTick(); }
  return () => {
    const n = useCommandFeed.getState().users - 1;
    useCommandFeed.setState({ users: n });
    if (n <= 0 && feedTimer !== null) { window.clearTimeout(feedTimer); feedTimer = null; }
  };
}

/** Pull fresh data now (after Refresh / Done / Drop). */
export function pokeCommandFeed(s?: CommandState | null): void {
  if (s) useCommandFeed.getState().set(s);
  else void fetchCommandState().then((x) => x && useCommandFeed.getState().set(x));
  if (feedTimer !== null) { window.clearTimeout(feedTimer); feedTimer = window.setTimeout(feedTick, 2500); }
}

// ---- home screen style: the command-center HUD (trial, 2026-11-29) or the classic one -----------
// 2026-12-31 ("everything is clogged in the same place"): a third, simple one, which everybody starts with; chosen in
// the menu behind "More" on the left.
export type HomeStyle = 'simple' | 'hud' | 'classic';
export const HOME_STYLES: [HomeStyle, string][] = [['simple', 'Simple'], ['hud', 'With all cards'], ['classic', 'Classic']];
const HOME_KEY = 'jarvis-home-screen';
function readHome(): HomeStyle {
  try { return HOME_STYLES.find(([k]) => k === localStorage.getItem(HOME_KEY))?.[0] ?? 'simple'; } catch { return 'simple'; }
}
export const useHomeStyle = create<{ style: HomeStyle; setStyle: (s: HomeStyle) => void }>((set) => ({
  style: readHome(),
  setStyle: (style) => { try { localStorage.setItem(HOME_KEY, style); } catch { /* private mode */ } set({ style }); },
}));

// Local change (2026-11-30, the user: "if i press the todays work it should open to the app and say
// what is the thing"): clicking one of today's top actions opens a new chat in which Jarvis looks
// into it (the email, event, reminder, news story...), explains it aloud and opens the place where
// it is done. explainVoice.pending makes ChatArea read that one reply aloud even when spoken
// replies are switched off.
export const explainVoice = { pending: false };

export function explainCommandItem(it: CommandItem, navigate: (to: string) => void): void {
  useAppStore.getState().startNewChat();
  explainVoice.pending = true;
  const visible = `What's this about? “${it.title}”`;
  const api = `${visible}\n\n[This is one of today's top actions on the user's Command center`
    + (it.why ? ` (the advisor's reason: ${it.why})` : '')
    + '. Find out what it is really about with your tools when it concerns an email, a calendar event, '
    + 'a reminder, a news story or the PC. Then explain it in a few short spoken sentences: what it is, '
    + 'why it matters today and what to do next. If it is done in one particular place (an email in '
    + 'Gmail, a web page, an app on this PC), open that for the user with open_website or open_app and '
    + 'say you have opened it. No lists or headings - this answer is read aloud.]';
  navigate('/');
  window.setTimeout(() => useAppStore.getState().requestResend(visible, api), 60);
}

// Local change (2026-12-01, "Continue on phone"): chats are shared between every device that opens
// Jarvis (the PC app window and the phone over Tailscale) through the server
// (server/chat_sync_router.py). Each device still keeps its own copy in localStorage; this module
// sends changed chats up a moment after they are saved, and every few seconds fetches what changed
// elsewhere. The newer copy of a chat wins; deletions travel too. Which chat is open stays per device.
import { apiFetch } from './api';
import type { Conversation, ConversationStore } from '../types';

const KEY = 'openjarvis-conversations';
const META = 'jarvis-chat-sync';
type Meta = { since: number; pushed: Record<string, string> };

const sig = (c: Conversation) =>
  `${c.updatedAt}|${c.messages?.length ?? 0}|${c.title}|${c.pinned ? 1 : 0}|${c.titleEdited ? 1 : 0}`;

function readStore(): ConversationStore {
  try {
    const s = JSON.parse(localStorage.getItem(KEY) || 'null');
    if (s && s.version === 1) return s;
  } catch { /* fall through */ }
  return { version: 1, conversations: {}, activeId: null };
}
function readMeta(): Meta {
  try {
    const m = JSON.parse(localStorage.getItem(META) || 'null');
    if (m && typeof m.since === 'number') return m;
  } catch { /* fall through */ }
  return { since: 0, pushed: {} };
}
const writeMeta = (m: Meta) => { try { localStorage.setItem(META, JSON.stringify(m)); } catch { /* full */ } };

let pushTimer: number | undefined;
let busy = false;
let onRemote: ((changedIds: string[]) => void) | null = null;
let isStreaming: () => boolean = () => false;

/** Called by store.ts after every local save. */
export function scheduleChatPush(): void {
  if (!onRemote) return;                       // sync not started in this window (e.g. the mini window)
  window.clearTimeout(pushTimer);
  pushTimer = window.setTimeout(() => void push(), 1500);
}

async function push(): Promise<void> {
  if (busy) { scheduleChatPush(); return; }
  if (isStreaming()) { pushTimer = window.setTimeout(() => void push(), 3000); return; }
  busy = true;
  try {
    const store = readStore();
    const meta = readMeta();
    for (const c of Object.values(store.conversations)) {
      if (!c?.id || meta.pushed[c.id] === sig(c)) continue;
      const r = await apiFetch(`/v1/chats/${encodeURIComponent(c.id)}`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(c),
      });
      if (r.ok) meta.pushed[c.id] = sig(c);
    }
    for (const id of Object.keys(meta.pushed)) {
      if (store.conversations[id]) continue;
      const r = await apiFetch(`/v1/chats/${encodeURIComponent(id)}?at=${Date.now()}`, { method: 'DELETE' });
      if (r.ok) delete meta.pushed[id];
    }
    writeMeta(meta);
  } catch { /* offline: try again with the next save or pull */ } finally {
    busy = false;
  }
}

async function pull(): Promise<void> {
  if (busy || document.visibilityState === 'hidden') return;
  busy = true;
  const changed: string[] = [];
  try {
    const meta = readMeta();
    const r = await apiFetch(`/v1/chats/sync?since=${meta.since}`);
    if (!r.ok) return;
    const d: { now: number; chats: Conversation[]; deleted: { id: string; at: number }[] } = await r.json();
    const store = readStore();
    const streamingActive = isStreaming();
    for (const c of d.chats) {
      const mine = store.conversations[c.id];
      if (streamingActive && c.id === store.activeId) continue;          // finish the reply first
      // Deleted here but the delete isn't sent yet: don't bring it back unless it was changed
      // elsewhere after the copy we last had.
      const had = meta.pushed[c.id];
      if (!mine && had !== undefined && had !== '' && c.updatedAt <= Number(had.split('|')[0])) continue;
      if (!mine || c.updatedAt > mine.updatedAt
          || (c.updatedAt === mine.updatedAt && (c.messages?.length ?? 0) > (mine.messages?.length ?? 0))) {
        store.conversations[c.id] = c;
        meta.pushed[c.id] = sig(c);
        changed.push(c.id);
      } else if (meta.pushed[c.id] === undefined) {
        meta.pushed[c.id] = '';                    // ours is newer: make sure it gets sent
      }
    }
    for (const t of d.deleted) {
      const mine = store.conversations[t.id];
      if (mine && mine.updatedAt <= t.at && !(streamingActive && t.id === store.activeId)) {
        delete store.conversations[t.id];
        if (store.activeId === t.id) store.activeId = null;
        changed.push(t.id);
      }
      delete meta.pushed[t.id];
    }
    if (changed.length) localStorage.setItem(KEY, JSON.stringify(store));
    meta.since = d.now;
    writeMeta(meta);
  } catch { /* server restarting or offline */ } finally {
    busy = false;
  }
  if (changed.length && onRemote) onRemote(changed);
  // anything local that the server hasn't got yet (first run, offline edits)
  const store = readStore();
  const meta = readMeta();
  if (Object.values(store.conversations).some((c) => meta.pushed[c.id] !== sig(c))
      || Object.keys(meta.pushed).some((id) => !store.conversations[id])) void push();
}

/** Start syncing in this window (Layout.tsx). Returns a stop function. */
export function startChatSync(onChange: (changedIds: string[]) => void, streaming: () => boolean): () => void {
  onRemote = onChange;
  isStreaming = streaming;
  void pull();
  const t = window.setInterval(() => void pull(), 6000);
  const vis = () => { if (document.visibilityState === 'visible') void pull(); };
  document.addEventListener('visibilitychange', vis);
  window.addEventListener('focus', vis);
  return () => {
    onRemote = null;
    window.clearInterval(t);
    document.removeEventListener('visibilitychange', vis);
    window.removeEventListener('focus', vis);
  };
}

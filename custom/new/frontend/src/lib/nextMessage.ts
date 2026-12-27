// The grey suggestion in the message box (2026-12-25, "add this feature to him"): what you'll probably ask next, ready for Tab.
// After an answer the server guesses it (server/next_message.py). On the empty home page nobody is asked: something you have typed
// around this time on other days comes back in your own words. Nothing is ever sent by itself.
import { apiFetch } from './api';

export type Said = { at: number; text: string };

const SMALL = new Set(('a an and are be can check could did do does for from give go have hey hi how i if in is it jarvis me my of on or please show sir tell '
  + 'that the this to was what when will with would you your').split(' '));
// the same kinds of message the server never suggests (RISKY in next_message.py)
const RISKY = /\b(delete|erase|wipe|uninstall|format|remove|send|forward|post|publish|share|pay|buy|order|purchase|book|transfer|donate|subscribe|unsubscribe|password|passcode|otp|pin|cvv|shut ?down|factory reset)\b/i;
const DAY = 86_400_000;

const words = (t: string) => new Set((t.toLowerCase().replace(/['\u2019]s\b/g, '').match(/[\p{L}\p{N}]+/gu) || []).filter((w) => !SMALL.has(w)));

/** The same request in other words: "did today's videos go public" and "check if today's videos went public". */
export function alike(a: string, b: string): boolean {
  if (a.trim().toLowerCase() === b.trim().toLowerCase()) return true;
  const x = words(a), y = words(b), small = Math.min(x.size, y.size), both = [...x].filter((w) => y.has(w)).length;
  return small > 1 && both > 1 && both / small >= 0.75;
}

/** Something typed around this time on at least two other days (and not yet today), in the words used last; '' when there is none. */
export function habit(said: Said[], now = Date.now()): string {
  const day = (t: number) => new Date(t).toDateString(), clock = (t: number) => { const d = new Date(t); return d.getHours() * 60 + d.getMinutes(); };
  const apart = (t: number) => { const m = Math.abs(clock(t) - clock(now)); return Math.min(m, 1440 - m); };
  const near = said.filter((s) => s.at <= now && now - s.at < 21 * DAY && apart(s.at) <= 75)
    .map((s) => ({ at: s.at, text: s.text.trim() }))
    .filter((s) => s.text.length > 4 && s.text.length <= 90 && !/[\n\r]|https?:|\u{1F4CE}|\u{1F50D}/u.test(s.text) && !RISKY.test(s.text) && (words(s.text).size > 0))
    .sort((a, b) => b.at - a.at);
  let best = { days: 1, text: '' };
  const seen: string[] = [];
  for (const s of near) {
    if (seen.some((t) => alike(t, s.text))) continue;
    seen.push(s.text);
    const same = near.filter((o) => alike(o.text, s.text)), days = new Set(same.map((o) => day(o.at)));
    if (!days.has(day(now)) && days.size > best.days) best = { days: days.size, text: s.text };
  }
  return best.text;
}

/** What to show in grey after an answer; '' when nothing stands out. */
export async function nextMessage(messages: { role: string; content: string }[], signal?: AbortSignal): Promise<string> {
  const r = await apiFetch('/v1/next-message', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ messages: messages.slice(-8).map((m) => ({ role: m.role, content: m.content.slice(0, 6000) })),
      now: new Date().toLocaleString('en-IN', { dateStyle: 'full', timeStyle: 'short' }) }),
  });
  if (!r.ok) return '';
  const d = await r.json().catch(() => ({}));
  return typeof d.text === 'string' ? d.text : '';
}

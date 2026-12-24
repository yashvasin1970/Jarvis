/**
 * Local change (2026-11-29): Jarvis's command center, from the user's video ("Complete Guide to
 * building Jarvis with Claude"). One screen with today at a glance:
 *  - the advisor's top three actions (with Done / Drop) and older advice still open
 *    (the "accountability loop": flagged after three days),
 *  - what the read-only scout gathered: weather, calendar, unread email, reminders, scheduled
 *    tasks, PC health, Jarvis's own health and top news ("Unavailable" when it couldn't check),
 *  - "Morning brief" (Jarvis says it out loud) and the orb (click it, or press Space) to talk to
 *    him through the voice bar.
 * Data: /v1/command (server/command_router.py).
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { RefreshCw, Volume2, Square, Check, X, AlertTriangle, ArrowLeft } from 'lucide-react';
import { useNavigate } from 'react-router';
import { useAppStore } from '../lib/store';
import { apiFetch } from '../lib/api';
import {
  COMMAND_TILES as TILES, TIER_NAMES as TIER, checkedAgo as ago, explainCommandItem, fetchCommandState,
  markCommandItem, type CommandState as State,
} from '../lib/command';
import { JarvisMark } from '../components/JarvisMark';
import { WorkingOrb } from '../components/WorkingOrb';
import { useVoiceMode } from '../lib/voiceMode';
import { CommandTile } from '../components/Command/CommandTile';


function greeting(): string {
  const h = new Date().getHours();
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening';
}

export function CommandCenterPage() {
  // 2026-11-29 ("when i press command center the sidebar should be hidden and utilise full
  // screen"): the sidebar folds away while this screen is open and comes back as it was after.
  const navigate = useNavigate();
  useEffect(() => {
    const wasOpen = useAppStore.getState().sidebarOpen;
    useAppStore.getState().setSidebarOpen(false);
    return () => { if (wasOpen) useAppStore.getState().setSidebarOpen(true); };
  }, []);
  const [st, setSt] = useState<State | null>(null);
  const [now, setNow] = useState(new Date());
  const [brief, setBrief] = useState<'idle' | 'thinking' | 'speaking'>('idle');
  const [briefText, setBriefText] = useState('');
  const [listening, setListening] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);

  const load = useCallback(async (fresh = false) => {
    const s = await fetchCommandState(fresh);
    if (s) setSt(s);
  }, []);

  useEffect(() => {
    void load();   // the server sends the scout out by itself if the facts are over an hour old
    const clock = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(clock);
  }, [load]);

  // poll faster while the scout is out
  useEffect(() => {
    const t = window.setInterval(() => void load(), st?.running ? 2500 : 30000);
    return () => window.clearInterval(t);
  }, [load, st?.running]);

  const refresh = async () => {
    await apiFetch('/v1/command/refresh', { method: 'POST' });
    setSt((s) => (s ? { ...s, running: true } : s));
    window.setTimeout(() => void load(), 800);
  };

  const mark = async (id: string, status: 'done' | 'dropped') => {
    const s = await markCommandItem(id, status);
    if (s) setSt(s);
  };

  const stopBrief = () => {
    audio.current?.pause();
    audio.current = null;
    setBrief('idle');
  };

  const playBrief = async () => {
    if (brief !== 'idle') { stopBrief(); return; }
    setBrief('thinking');
    try {
      const r = await apiFetch('/v1/command/brief', { method: 'POST' });
      const { text } = await r.json();
      setBriefText(text || '');
      if (!text) { setBrief('idle'); return; }
      const s = await apiFetch('/v1/speech/synthesize', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
      });
      const url = URL.createObjectURL(await s.blob());
      const a = new Audio(url);
      audio.current = a;
      a.onended = () => { setBrief('idle'); URL.revokeObjectURL(url); };
      setBrief('speaking');
      await a.play();
    } catch {
      setBrief('idle');
    }
  };

  // 2026-11-29: talk to Jarvis right here - the big orb takes over the window (no pop-up).
  const talk = useCallback(async () => {
    setListening(true);
    stopBrief();
    useVoiceMode.getState().start();
    window.setTimeout(() => setListening(false), 1200);
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  // Space bar = talk (like the video), unless typing somewhere
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.code === 'Space' && !e.repeat && !useVoiceMode.getState().active && !['INPUT', 'TEXTAREA', 'BUTTON'].includes(t.tagName) && !t.isContentEditable) {
        e.preventDefault();
        void talk();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [talk]);

  const sections = st?.sections ?? {};
  const renderTile = (t: (typeof TILES)[number], side: 'left' | 'right') => (
    <CommandTile key={t.key} tile={t} section={sections[t.key]} side={side} />
  );
  const nags = (st?.still_open ?? []).filter((i) => i.nag).length + (st?.top ?? []).filter((i) => i.nag).length;

  return (
    <div className="cc-page">
      <div className="cc-grid-bg" aria-hidden />
      <header className="cc-top">
        <div className="flex items-center gap-3">
          <button type="button" className="cc-btn cc-back" onClick={() => navigate('/')} title="Back to the chat">
            <ArrowLeft size={16} /> Chat
          </button>
          <JarvisMark size={30} active={!!st?.running} />
          <div>
            <div className="cc-title">Command center</div>
            <div className="cc-sub">
              {now.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })} ·{' '}
              {now.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}
            </div>
            {/* phones: "checked …" sits here instead of a chip, so the two buttons fit on one row */}
            <div className="cc-sub cc-checked-inline">
              {st?.running ? 'Scout is checking…' : `Checked ${ago(st?.at ?? null)}`}
            </div>
          </div>
        </div>
        <div className="cc-top-actions flex items-center gap-2">
          <span className="cc-chip" title="When the scout last gathered the facts">
            {st?.running ? 'Scout is checking…' : `Checked ${ago(st?.at ?? null)}`}
          </span>
          <button type="button" className="cc-btn" onClick={() => void refresh()} disabled={!!st?.running}
            title="Gather everything again now">
            <RefreshCw size={16} className={st?.running ? 'animate-spin' : ''} /> Refresh
          </button>
          <button type="button" className="cc-btn cc-btn-strong" onClick={() => void playBrief()}
            title="Jarvis says today's brief out loud">
            {brief === 'idle' ? <Volume2 size={16} /> : <Square size={14} />}
            {brief === 'thinking' ? 'Preparing…' : brief === 'speaking' ? 'Stop' : 'Morning brief'}
          </button>
        </div>
      </header>

      {/* 2026-11-29 ("make the orb and place it in the center surround it with the other"): an Iron
          Man-style HUD - the orb in the middle, four tiles on each side wired to it, the day's
          actions under it. Narrow windows stack it: orb, actions, tiles. */}
      <main className="cc-hud">
        <div className="cc-side cc-left">
          {TILES.slice(0, 4).map((t) => renderTile(t, 'left'))}
        </div>

        <div className="cc-center">
          <div className="cc-orb-wrap">
            <div className="cc-ring r1" aria-hidden />
            <div className="cc-ring r2" aria-hidden />
            <div className="cc-ring r3" aria-hidden />
            <button type="button" className={`cc-orb ${listening ? 'is-on' : ''}`} onClick={() => void talk()}
              title="Talk to Jarvis (or press Space)" aria-label="Talk to Jarvis">
              <WorkingOrb size={210} />
            </button>
          </div>
          <div className="cc-greet">{greeting()}, sir.</div>
          <div className="cc-summary">
            {st?.summary || (st?.running ? 'Gathering today’s facts…' : st?.at ? 'Nothing pressing today.' : 'Press Refresh to gather today’s facts.')}
          </div>
          {briefText && <div className="cc-brief">“{briefText}”</div>}
          <div className="cc-hint">Click the orb or press Space to talk · say “Jarvis, brief me”</div>

            <section className="cc-panel cc-actions">
              <div className="cc-panel-head">
                <span>Today’s top actions</span>
                {nags > 0 && <span className="cc-nag"><AlertTriangle size={13} /> {nags} waiting 3+ days</span>}
              </div>
              {(st?.top ?? []).length === 0 && (
                <div className="cc-empty">{st?.running ? 'The advisor is thinking…' : 'No actions for today.'}</div>
              )}
              <ol className="cc-list">
                {(st?.top ?? []).map((it, i) => (
                  <li key={it.id} className={`cc-action tier-${it.tier}`}>
                    <span className="cc-rank">{i + 1}</span>
                    <div className="flex-1 min-w-0 cc-explain" role="button" tabIndex={0} title="Click: Jarvis tells you what this is about"
                      onClick={() => explainCommandItem(it, navigate)}
                      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); explainCommandItem(it, navigate); } }}>
                      <div className="cc-action-title">{it.title}</div>
                      {it.why && <div className="cc-why">{it.why}</div>}
                      <div className="cc-meta">
                        <span className={`cc-tier tier-${it.tier}`}>{TIER[it.tier] ?? 'Action'}</span>
                        {it.days_open > 0 && <span className={it.nag ? 'cc-old' : ''}>suggested {it.days_open} day{it.days_open === 1 ? '' : 's'} ago</span>}
                      </div>
                    </div>
                    <div className="cc-item-btns">
                      <button type="button" onClick={() => void mark(it.id, 'done')} title="Done" aria-label="Done"><Check size={16} /></button>
                      <button type="button" onClick={() => void mark(it.id, 'dropped')} title="Drop it" aria-label="Drop it"><X size={16} /></button>
                    </div>
                  </li>
                ))}
              </ol>
              {(st?.still_open ?? []).length > 0 && (
                <>
                  <div className="cc-panel-head cc-sub-head"><span>Still open from earlier</span></div>
                  <ul className="cc-list">
                    {st!.still_open.map((it) => (
                      <li key={it.id} className={`cc-action small ${it.nag ? 'is-nag' : ''}`}>
                        <div className="flex-1 min-w-0 cc-explain" role="button" tabIndex={0} title="Click: Jarvis tells you what this is about"
                          onClick={() => explainCommandItem(it, navigate)}
                          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); explainCommandItem(it, navigate); } }}>
                          <div className="cc-action-title">{it.title}</div>
                          <div className="cc-meta"><span className={it.nag ? 'cc-old' : ''}>open {it.days_open} day{it.days_open === 1 ? '' : 's'}</span></div>
                        </div>
                        <div className="cc-item-btns">
                          <button type="button" onClick={() => void mark(it.id, 'done')} title="Done" aria-label="Done"><Check size={15} /></button>
                          <button type="button" onClick={() => void mark(it.id, 'dropped')} title="Drop it" aria-label="Drop it"><X size={15} /></button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </section>
        </div>

        <div className="cc-side cc-right">
          {TILES.slice(4).map((t) => renderTile(t, 'right'))}
        </div>
      </main>
    </div>
  );
}

export default CommandCenterPage;

// Local change (2026-11-29, "make the home look like command center", a trial): the chat's home
// screen as the command center's HUD - the orb in its rings in the middle (click it to talk), the
// greeting and the day's summary under it, then the message box (ChatArea's InputArea) and the top
// actions; the tiles stand round it on wide windows (HomeHudSides). "Classic home" switches back.
import { useEffect } from 'react';
import { useNavigate } from 'react-router';
import { ChevronRight } from 'lucide-react';
import { COMMAND_TILES, explainCommandItem, joinCommandFeed, useCommandFeed } from '../../lib/command';
import { useVoiceMode } from '../../lib/voiceMode';
import { WorkingOrb } from '../WorkingOrb';
import { CommandTile } from '../Command/CommandTile';

export function HomeHudCenter({ greeting }: { greeting: string }) {
  const st = useCommandFeed((f) => f.st);
  useEffect(() => joinCommandFeed(), []);
  return (
    <div className="hh-center">
      <div className="cc-orb-wrap hh-orb-wrap">
        <button type="button" className="cc-orb" onClick={() => useVoiceMode.getState().start()}
          title="Talk to Jarvis" aria-label="Talk to Jarvis">
          <WorkingOrb size={168} />
        </button>
      </div>
      <h1 className="jarvis-greeting hh-greeting">{greeting}</h1>
      <p className="hh-sub">
        {st?.summary || 'What can I do for you?'}
      </p>
    </div>
  );
}

/** The tiles round the middle column (only on windows wide enough for them). */
export function HomeHudSides() {
  const st = useCommandFeed((f) => f.st);
  useEffect(() => joinCommandFeed(), []);
  const sections = st?.sections ?? {};
  return (
    <>
      <div className="hh-side hh-left" aria-label="Today at a glance">
        {COMMAND_TILES.slice(0, 4).map((t) => (
          <CommandTile key={t.key} tile={t} section={sections[t.key]} side="left" maxLines={2} compact />
        ))}
      </div>
      <div className="hh-side hh-right" aria-label="PC, Jarvis and news">
        {COMMAND_TILES.slice(4).map((t) => (
          <CommandTile key={t.key} tile={t} section={sections[t.key]} side="right" maxLines={t.key === 'news' ? 3 : 2} compact />
        ))}
      </div>
    </>
  );
}

/** The simple home (2026-12-31): Jarvis and the greeting, nothing else above the message box. */
export function HomeSimple({ greeting }: { greeting: string }) {
  return (
    <div className="hs-top">
      <button type="button" className="hs-orb" onClick={() => useVoiceMode.getState().start()} title="Talk to Jarvis" aria-label="Talk to Jarvis">
        <WorkingOrb size={132} />
      </button>
      <h1 className="jarvis-greeting">{greeting}</h1>
    </div>
  );
}

/** One quiet line about today at the bottom of the simple home; the cards themselves are on the Today page. */
export function TodayLine() {
  const navigate = useNavigate();
  const st = useCommandFeed((f) => f.st);
  useEffect(() => joinCommandFeed(), []);
  const facts = COMMAND_TILES.filter((t) => ['weather', 'calendar', 'email', 'pc'].includes(t.key) || (t.key === 'reminders' && (st?.sections?.reminders?.count ?? 0) > 0))
    .map((t) => ({ ...t, text: st?.sections?.[t.key]?.status === 'ok' ? st.sections[t.key].headline : '' })).filter((t) => t.text);
  const top = st?.top ?? [];
  if (!facts.length && !top.length) return null;
  return (
    <section className="hs-today" aria-label="Today">
      {top.length > 0 && (
        <button type="button" className="hs-first" onClick={() => explainCommandItem(top[0], navigate)} title="Click: Jarvis tells you what this is about">
          <span>First today</span> {top[0].title}
        </button>
      )}
      <button type="button" className="hs-facts" onClick={() => navigate('/command')} title="Open Today">
        {facts.map(({ key, icon: Icon, text }) => <span key={key}><Icon size={15} /> {text}</span>)}
        <b>{top.length > 1 ? `${top.length - 1} more to do` : 'Open Today'} <ChevronRight size={15} /></b>
      </button>
    </section>
  );
}

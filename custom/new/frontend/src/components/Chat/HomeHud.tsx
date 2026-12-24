// Local change (2026-11-29, "make the home look like command center", a trial): the chat's home
// screen as the command center's HUD - the orb in its rings in the middle (click it to talk), the
// greeting and the day's summary under it, then the message box (ChatArea's InputArea) and the top
// actions; the tiles stand round it on wide windows (HomeHudSides). "Classic home" switches back.
import { useEffect } from 'react';
import { COMMAND_TILES, joinCommandFeed, useCommandFeed, useHomeStyle } from '../../lib/command';
import { useVoiceMode } from '../../lib/voiceMode';
import { WorkingOrb } from '../WorkingOrb';
import { CommandTile } from '../Command/CommandTile';

export function HomeHudCenter({ greeting }: { greeting: string }) {
  const st = useCommandFeed((f) => f.st);
  useEffect(() => joinCommandFeed(), []);
  return (
    <div className="hh-center">
      <div className="cc-orb-wrap hh-orb-wrap">
        <div className="cc-ring r1" aria-hidden />
        <div className="cc-ring r2" aria-hidden />
        <div className="cc-ring r3" aria-hidden />
        <button type="button" className="cc-orb" onClick={() => useVoiceMode.getState().start()}
          title="Talk to Jarvis" aria-label="Talk to Jarvis">
          <WorkingOrb size={128} />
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

export function HomeStyleSwitch() {
  const style = useHomeStyle((s) => s.style);
  const setStyle = useHomeStyle((s) => s.setStyle);
  return (
    <button type="button" className="hh-switch" onClick={() => setStyle(style === 'hud' ? 'classic' : 'hud')}>
      {style === 'hud' ? 'Classic home' : 'Command center home'}
    </button>
  );
}

// Local change (2026-11-29): one command-center tile, used by the full screen (pages/CommandCenterPage)
// and the HUD home screen (components/Chat/HomeHud). PC health shows bars, updated live every few
// seconds while the tile is on screen ("update the pc health in real time"; /v1/command/pc-live).
import { useEffect, useState } from 'react';
import type { CommandBar, CommandSection } from '../../lib/command';
import { COMMAND_TILES } from '../../lib/command';
import { apiFetch } from '../../lib/api';

type Props = {
  tile: (typeof COMMAND_TILES)[number];
  section?: CommandSection;
  side?: 'left' | 'right';
  maxLines?: number;
  compact?: boolean;
};

const LIVE_EVERY_MS = 3000;

/** Live PC bars while `on`; null until the first reading (or if the server can't give them). */
function useLivePcBars(on: boolean): CommandBar[] | null {
  const [bars, setBars] = useState<CommandBar[] | null>(null);
  useEffect(() => {
    if (!on) return;
    let stop = false;
    let timer = 0;
    const tick = async () => {
      if (!document.hidden) {
        try {
          const r = await apiFetch('/v1/command/pc-live');
          const d = r.ok ? await r.json() : null;
          if (!stop && d?.bars?.length) setBars(d.bars as CommandBar[]);
        } catch { /* server restarting: keep the last bars */ }
      }
      if (!stop) timer = window.setTimeout(tick, LIVE_EVERY_MS);
    };
    void tick();
    return () => { stop = true; window.clearTimeout(timer); };
  }, [on]);
  return bars;
}

export function CommandTile({ tile: { key, icon: Icon }, section: sec, side, maxLines = 4, compact = false }: Props) {
  const live = useLivePcBars(key === 'pc');
  const off = !sec || sec.status !== 'ok';
  const bars = live ?? (!off ? sec?.bars : undefined);
  const warnings = sec && !off ? sec.lines.filter((l) => l.startsWith('⚠')) : [];
  return (
    <div className={`cc-tile ${side ? `side-${side}` : ''} ${off && !live ? 'is-off' : ''} ${compact ? 'is-compact' : ''}`}>
      <div className="cc-tile-head">
        <Icon size={compact ? 14 : 16} /> {sec?.title ?? (key === 'pc' ? 'PC health' : key)}
        {live && <span className="cc-live" title="Updates every few seconds">Live</span>}
      </div>
      <div className="cc-tile-headline">
        {sec ? (off ? (live ? 'Live readings' : 'Unavailable') : sec.headline || '—') : live ? 'Live readings' : '…'}
      </div>
      {off && !live && sec?.reason && !compact && <div className="cc-tile-reason">{sec.reason}</div>}
      {bars && bars.length > 0 ? (
        <>
          <div className="cc-bars">
            {bars.map((b) => (
              <div key={b.label} className={`cc-bar is-${b.level}`} title={`${b.label}: ${b.text}`}>
                <div className="cc-bar-top"><span>{b.label}</span><span>{b.text}</span></div>
                <div className="cc-bar-track"><div className="cc-bar-fill" style={{ width: `${Math.max(2, b.value)}%` }} /></div>
              </div>
            ))}
          </div>
          {warnings.length > 0 && (
            <ul className="cc-tile-lines">{warnings.slice(0, 3).map((l, i) => <li key={i}>{l}</li>)}</ul>
          )}
        </>
      ) : !off && sec.lines.length > 0 && maxLines > 0 && (
        <ul className="cc-tile-lines">{sec.lines.slice(0, maxLines).map((l, i) => <li key={i}>{l}</li>)}</ul>
      )}
    </div>
  );
}

// Local change (2026-11-29, "add it to the main interface"): the command center on the chat's home
// screen, under the message box - today's top actions (Done / Drop) and, unless the HUD home shows
// the tiles round the orb, a row of small tiles. The full screen is /command ("Open").
import { useEffect } from 'react';
import { useNavigate } from 'react-router';
import { Check, X, RefreshCw, Maximize2, AlertTriangle } from 'lucide-react';
import {
  COMMAND_TILES, TIER_NAMES, checkedAgo, explainCommandItem, joinCommandFeed, markCommandItem, pokeCommandFeed,
  refreshCommand, useCommandFeed,
} from '../../lib/command';

export function CommandStrip({ tiles = true, summary = true }: { tiles?: boolean; summary?: boolean }) {
  const navigate = useNavigate();
  const st = useCommandFeed((f) => f.st);
  useEffect(() => joinCommandFeed(), []);

  const mark = async (id: string, status: 'done' | 'dropped') => {
    pokeCommandFeed(await markCommandItem(id, status));
  };

  const top = st?.top ?? [];
  const nags = (st?.still_open ?? []).filter((i) => i.nag).length;

  return (
    <section className="cc-strip" aria-label="Command center">
      <div className="cc-strip-head">
        <span className="cc-strip-title">{tiles ? 'Command center' : 'Today’s top actions'}</span>
        <span className="cc-strip-sub">{st?.running ? 'Scout is checking…' : `Checked ${checkedAgo(st?.at ?? null)}`}</span>
        <span className="flex-1" />
        <button type="button" className="cc-strip-btn" disabled={!!st?.running}
          onClick={async () => { await refreshCommand(); pokeCommandFeed(); }}
          title="Gather everything again now" aria-label="Refresh">
          <RefreshCw size={14} className={st?.running ? 'animate-spin' : ''} />
        </button>
        <button type="button" className="cc-strip-btn" onClick={() => navigate('/command')} title="Open the full command center">
          <Maximize2 size={14} /> <span>Open</span>
        </button>
      </div>

      {tiles && summary && st?.summary && <div className="cc-strip-summary">{st.summary}</div>}

      <ol className="cc-strip-actions">
        {top.length === 0 && (
          <li className="cc-strip-empty">{st?.running || !st ? 'The advisor is looking at today…' : 'No actions for today.'}</li>
        )}
        {top.map((it, i) => (
          <li key={it.id} className={`cc-strip-action tier-${it.tier}`}>
            <span className="cc-rank">{i + 1}</span>
            <div className="flex-1 min-w-0 cc-explain" role="button" tabIndex={0}
              onClick={() => explainCommandItem(it, navigate)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); explainCommandItem(it, navigate); } }}
              title={`${it.why ? it.why + '\n\n' : ''}Click: Jarvis tells you what this is about`}>
              <div className="cc-strip-action-title">{it.title}</div>
              <div className="cc-meta">
                <span className={`cc-tier tier-${it.tier}`}>{TIER_NAMES[it.tier] ?? 'Action'}</span>
                {it.nag && <span className="cc-old">waiting {it.days_open} days</span>}
              </div>
            </div>
            <div className="cc-item-btns">
              <button type="button" onClick={() => void mark(it.id, 'done')} title="Done" aria-label="Done"><Check size={15} /></button>
              <button type="button" onClick={() => void mark(it.id, 'dropped')} title="Drop it" aria-label="Drop it"><X size={15} /></button>
            </div>
          </li>
        ))}
      </ol>
      {nags > 0 && (
        <button type="button" className="cc-strip-nag" onClick={() => navigate('/command')}>
          <AlertTriangle size={13} /> {nags} older suggestion{nags === 1 ? '' : 's'} still waiting
        </button>
      )}

      {tiles && (
        <div className="cc-strip-tiles">
          {COMMAND_TILES.map(({ key, icon: Icon, short }) => {
            const s = st?.sections?.[key];
            const off = !s || s.status !== 'ok';
            return (
              <button type="button" key={key} className={`cc-mini ${off ? 'is-off' : ''}`} onClick={() => navigate('/command')}
                title={off ? (s?.reason || 'Unavailable') : [s.headline, ...s.lines.slice(0, 3)].join('\n')}>
                <span className="cc-mini-head"><Icon size={13} /> {short}</span>
                <span className="cc-mini-value">{s ? (off ? 'Unavailable' : s.headline || '—') : '…'}</span>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}

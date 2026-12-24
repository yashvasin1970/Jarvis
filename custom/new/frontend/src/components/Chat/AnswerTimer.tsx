import { useAppStore } from '../../lib/store';

// Local change (2026-12-24, "when he is answering beside the icon make him count the time"): the
// seconds Jarvis has been working on the current answer, counting up beside his icon.

/** 4.2s, 59.9s, then 1:00, 1:01 ... */
export function formatElapsed(ms: number): string {
  const tenths = Math.max(0, Math.floor(ms / 100));
  if (tenths < 600) return `${(tenths / 10).toFixed(1)}s`;
  const s = Math.floor(tenths / 10);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function AnswerTimer({ className = '' }: { className?: string }) {
  const ms = useAppStore((s) => s.streamState.elapsedMs);
  // hidden from screen readers: it changes ten times a second
  return <span className={`answer-timer ${className}`} aria-hidden="true">{formatElapsed(ms)}</span>;
}

/** What he is doing, in a word or two ("Checking the weather"). */
export function phaseLabel(phase: string | undefined, writing: boolean): string {
  const text = (phase || '').replace(/(\.{3}|…)\s*$/, '').trim();
  if (!text) return writing ? 'Writing' : 'Thinking';
  return text === 'Generating' ? 'Thinking' : text;
}

/** The row beside the icon: the name when done; what he's doing and the running time while he works. */
export function AnswerHead({ live, phase, writing = false }: { live: boolean; phase?: string; writing?: boolean }) {
  return (
    <div className="answer-head">
      {live ? (
        <>
          <span className="answer-phase" role="status" aria-live="polite">{phaseLabel(phase, writing)}</span>
          <AnswerTimer />
        </>
      ) : <span className="answer-name">Jarvis</span>}
    </div>
  );
}

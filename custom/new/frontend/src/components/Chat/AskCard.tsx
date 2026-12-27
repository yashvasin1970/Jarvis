import { useEffect, useRef, useState } from 'react';
import { ArrowUp, Check, LoaderCircle, Mic, Square } from 'lucide-react';
import { useSpeech } from '../../hooks/useSpeech';
import { chosenOption, type AskCardData } from '../../lib/askCard';
import { answerCard } from '../../lib/chatControls';

// Local change (2026-12-25, the user's picture): Jarvis asks with a card - the question, options A, B, C with a line
// about each, his own pick marked "Recommended", and "Something else" to type or say. A click answers him.

const LETTER = (i: number) => String.fromCharCode(65 + i);

function SomethingElse({ letter }: { letter: string }) {
  const [text, setText] = useState('');
  const box = useRef<HTMLInputElement>(null);
  const { state, available, error, startRecording, stopRecording } = useSpeech();

  const mic = async () => {
    if (state !== 'recording') return startRecording();
    try {
      const heard = await stopRecording();
      if (heard) setText((t) => (t ? `${t} ${heard}` : heard));
      box.current?.focus();
    } catch { /* the reason is in `error` */ }
  };

  return (
    <form className="ask-row ask-else" onSubmit={(e) => { e.preventDefault(); answerCard(text); }}>
      <span className="ask-letter" aria-hidden="true">{letter}</span>
      <input ref={box} value={text} onChange={(e) => setText(e.target.value)} placeholder="Something else"
        aria-label="Something else: type your own answer" />
      <span className="ask-tools">
      {available && (
        <button type="button" className={`ask-icon${state === 'recording' ? ' is-on' : ''}`} onClick={() => void mic()} disabled={state === 'transcribing'}
          title={error ?? (state === 'recording' ? 'Stop and use what I said' : 'Say it')} aria-label={state === 'recording' ? 'Stop recording' : 'Say your answer'}>
          {state === 'recording' ? <Square size={16} /> : state === 'transcribing' ? <LoaderCircle size={19} className="animate-spin" /> : <Mic size={20} strokeWidth={1.75} />}
        </button>
      )}
      {text.trim() && (
        <button type="submit" className="ask-icon ask-send" title="Send" aria-label="Send your answer"><ArrowUp size={18} /></button>
      )}
      </span>
    </form>
  );
}

interface Props {
  card: AskCardData;
  /** the newest message, and Jarvis has finished writing: it can be answered */
  active: boolean;
  /** what the user said next, if they have answered */
  reply?: string;
}

export function AskCard({ card, active, reply }: Props) {
  const chosen = chosenOption(card, reply);
  const preferred = Math.max(0, card.options.findIndex((o) => o.best));
  const [at, setAt] = useState(preferred);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => setAt(preferred), [preferred]);

  const move = (e: React.KeyboardEvent, i: number) => {
    const step = e.key === 'ArrowDown' ? 1 : e.key === 'ArrowUp' ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const rows = list.current?.querySelectorAll<HTMLElement>('button.ask-row, .ask-else input');
    rows?.[(i + step + rows.length) % rows.length]?.focus();
  };

  return (
    <div ref={list} className="ask-card" role="group" aria-label="Jarvis asks" data-active={active}>
      <p className="ask-question">{card.question}</p>
      {card.options.map((o, i) => (
        <button key={i} type="button" className="ask-row" disabled={!active} onClick={() => answerCard(o.title)}
          data-at={active ? i === at : i === chosen} data-chosen={i === chosen} onMouseEnter={() => setAt(i)} onFocus={() => setAt(i)} onKeyDown={(e) => move(e, i)}>
          <span className="ask-letter" aria-hidden="true">{i === chosen ? <Check size={17} /> : LETTER(i)}</span>
          <span className="ask-body">
            <span className="ask-title">{o.title}{o.best && <em>Recommended</em>}</span>
            {o.detail && <span className="ask-detail">{o.detail}</span>}
          </span>
          {i === chosen && <span className="sr-only">(your answer)</span>}
        </button>
      ))}
      {active && <SomethingElse letter={LETTER(card.options.length)} />}
      {chosen === -1 && reply && (
        <div className="ask-row" data-at="true">
          <span className="ask-letter" aria-hidden="true"><Check size={17} /></span>
          <span className="ask-body"><span className="ask-title">{reply.length > 160 ? `${reply.slice(0, 160)}…` : reply}</span></span>
        </div>
      )}
    </div>
  );
}

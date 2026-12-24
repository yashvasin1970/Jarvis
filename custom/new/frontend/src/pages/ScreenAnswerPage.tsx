// Local change (2026-11-09): the small "Jarvis answer" window (/screen-answer). When the chat's
// "Look at my screen" button is pressed, the main Jarvis window minimizes and this window opens
// in the bottom-right corner, on top of other windows. The main window still does the work and
// keeps the chat history; it sends the question and the answer here as they come in
// (lib/screenAnswer.ts). Follow-ups typed here are asked in the same chat.
import { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ArrowUp, Square, AppWindow, Volume2 } from 'lucide-react';
import { getBase } from '../lib/api';
import { ScreenIcon } from '../components/Chat/VisionIcons';
import { MINI_TITLE, SCREEN_CHANNEL, type MiniCommand, type MiniStateMsg } from '../lib/screenAnswer';

export function ScreenAnswerPage() {
  const [state, setState] = useState<MiniStateMsg | null>(null);
  const [waitedLong, setWaitedLong] = useState(false);
  const [text, setText] = useState('');
  const [pending, setPending] = useState(false);
  const chRef = useRef<BroadcastChannel | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    document.title = MINI_TITLE;
    if (typeof BroadcastChannel === 'undefined') return;
    const ch = new BroadcastChannel(SCREEN_CHANNEL);
    chRef.current = ch;
    ch.onmessage = (e: MessageEvent) => {
      if (e.data?.type === 'state') setState(e.data as MiniStateMsg);
    };
    const send = (m: MiniCommand) => ch.postMessage(m);
    send({ type: 'hello' });
    const t = window.setTimeout(() => setWaitedLong(true), 6000);
    const bye = () => send({ type: 'closed' });
    window.addEventListener('pagehide', bye);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener('pagehide', bye);
      ch.close();
    };
  }, []);

  const items = state?.items ?? [];
  const streaming = !!state?.streaming;
  const last = items[items.length - 1];
  const waiting = streaming && (!last || last.role !== 'assistant' || !last.content.trim());
  const lastQuestion = [...items].reverse().find((m) => m.role === 'user');
  const lookingNow = !!state?.looking || !!lastQuestion?.look;

  // a new answer started: the follow-up was taken
  useEffect(() => { if (streaming) setPending(false); }, [streaming]);

  // keep the newest text in view (unless the user scrolled up to read)
  useEffect(() => {
    const el = bodyRef.current;
    if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [state]);

  const post = (m: MiniCommand) => chRef.current?.postMessage(m);
  const ask = (look: boolean) => {
    if (streaming || pending || (!look && !text.trim())) return;
    post({ type: 'ask', text: text.trim(), look });
    setText('');
    setPending(true);
    window.setTimeout(() => setPending(false), 8000);
  };
  const openJarvis = () => {
    void fetch(`${getBase()}/v1/screen-window/restore`, { method: 'POST' }).catch(() => {});
  };

  const busy = streaming || pending;

  return (
    <div className="h-screen flex flex-col overflow-hidden" style={{ background: 'var(--color-bg)', color: 'var(--color-text)' }}>
      <header
        className="flex items-center gap-2 px-4 py-2.5 shrink-0"
        style={{ borderBottom: '1px solid var(--color-border)' }}
      >
        <ScreenIcon size={18} />
        <span className="text-[13px] font-medium">Your screen</span>
        <span className="flex-1" />
        <button
          type="button"
          onClick={openJarvis}
          className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[12px] cursor-pointer transition-colors hover:bg-[var(--color-bg-tertiary)]"
          style={{ color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
          title="Bring back the main Jarvis window (and close this one)"
        >
          <AppWindow size={13} />
          Open Jarvis
        </button>
      </header>

      <div ref={bodyRef} className="flex-1 overflow-y-auto px-4 py-3">
        {!state && (
          <div className="h-full flex flex-col items-center justify-center gap-3 text-center text-[13px]" style={{ color: 'var(--color-text-secondary)' }}>
            <ScreenIcon size={40} className={waitedLong ? '' : 'animate-pulse'} />
            {waitedLong
              ? 'Press the screen button in Jarvis to ask about your screen.'
              : 'Looking at your screen...'}
          </div>
        )}
        {items.map((m) => (m.role === 'user' ? (
          <div key={m.id} className="flex justify-end mb-2.5">
            <div
              className="max-w-[90%] px-3 py-1.5 rounded-xl text-[13px] leading-snug"
              style={{ background: 'var(--color-user-bubble)', color: 'var(--color-user-bubble-text)', wordBreak: 'break-word' }}
            >
              {m.content}
            </div>
          </div>
        ) : m.content.trim() ? (
          <div key={m.id} className="prose max-w-none mb-4 text-[14px] leading-relaxed">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
          </div>
        ) : null))}
        {waiting && (
          <div className="flex items-center gap-2.5 py-2 text-[13px]" style={{ color: 'var(--color-text-secondary)' }}>
            <ScreenIcon size={18} className="animate-pulse" />
            {state?.looking
              ? 'Looking at your screen...'
              : state?.phase && /\.\.\.$/.test(state.phase) && !/^(Generating|Agent thinking)/.test(state.phase)
                ? state.phase
                : lookingNow ? 'Looking at your screen...' : 'Thinking...'}
          </div>
        )}
      </div>

      {state?.speaking && (
        <div className="mx-4 mb-2 flex items-center gap-2 px-3 py-1.5 rounded-lg text-[12px]" style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-secondary)' }}>
          <Volume2 size={14} style={{ color: 'var(--color-accent)' }} />
          Reading it aloud
          <span className="flex-1" />
          <button type="button" onClick={() => post({ type: 'stop' })} className="cursor-pointer underline" style={{ color: 'var(--color-text)' }}>
            Stop
          </button>
        </div>
      )}

      <footer className="px-3 pb-3 pt-1 shrink-0">
        <div
          className="flex items-center gap-1 rounded-xl pl-3 pr-1.5 py-1.5"
          style={{ background: 'var(--color-input-bg)', border: '1px solid var(--color-input-border)' }}
        >
          <input
            ref={inputRef}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); ask(false); } }}
            placeholder={state ? 'Ask a follow-up...' : 'Ask about your screen...'}
            className="flex-1 min-w-0 bg-transparent outline-none text-[13.5px] py-1"
            style={{ color: 'var(--color-text)' }}
          />
          <button
            type="button"
            onClick={() => ask(true)}
            disabled={busy || !state}
            className="group p-1.5 rounded-lg cursor-pointer transition-colors text-[var(--color-text-secondary)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-tertiary)] disabled:opacity-40 disabled:cursor-default"
            title={text.trim() ? 'Look at my screen again and answer this' : 'Look at my screen again'}
            aria-label="Look again"
          >
            <ScreenIcon size={18} className="transition-transform duration-150 group-hover:scale-110" />
          </button>
          {streaming ? (
            <button
              type="button"
              onClick={() => post({ type: 'stop' })}
              className="p-1.5 rounded-lg cursor-pointer"
              style={{ background: 'var(--color-error)', color: 'var(--color-on-accent)' }}
              title="Stop"
              aria-label="Stop"
            >
              <Square size={15} />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => ask(false)}
              disabled={busy || !text.trim() || !state}
              className="p-1.5 rounded-lg cursor-pointer disabled:opacity-30 disabled:cursor-default"
              style={{ background: 'var(--color-accent)', color: 'var(--color-on-accent)' }}
              title="Send (Enter)"
              aria-label="Send"
            >
              <ArrowUp size={15} />
            </button>
          )}
        </div>
      </footer>
    </div>
  );
}

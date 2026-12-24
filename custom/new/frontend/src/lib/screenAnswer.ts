// Local change (2026-11-09): the small "Jarvis answer" window of the chat's screen button.
// The main window (minimized) still runs the chat and keeps the history; it mirrors the screen
// question and its answer (plus follow-ups) to the small window (/screen-answer) over this
// BroadcastChannel, and the small window sends follow-up questions back.

export const SCREEN_CHANNEL = 'jarvis-screen-answer';
export const MINI_TITLE = 'Jarvis answer';

export type MiniItem = {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  look?: boolean;        // a question about the screen (Jarvis takes a screenshot for it)
};

export type MiniStateMsg = {
  type: 'state';
  items: MiniItem[];
  streaming: boolean;
  looking: boolean;      // the screen tool is running (taking the screenshot / reading it)
  phase?: string;        // what Jarvis is doing ("Searching the web...")
  speaking: boolean;     // the answer is being read aloud
};

export type MiniCommand =
  | { type: 'hello' }                                // the small window opened: send the state
  | { type: 'ask'; text: string; look: boolean }     // a follow-up; look = look at the screen again
  | { type: 'stop' }                                 // stop the answer / stop talking
  | { type: 'closed' };                              // the small window was closed

/** The question as the user would say it ("Look at my screen: X" -> "X"). */
export function screenQuestion(content: string): string {
  const t = content.trim();
  if (/^look at my screen (again )?and tell me what'?s on it\.?$/i.test(t)) return "What's on my screen?";
  const m = t.match(/^look at my screen(?: again)?:\s*(.+)$/is);
  return m ? m[1] : t;
}

export function screenAsk(text: string, look: boolean): string {
  const q = text.trim();
  if (!look) return q;
  return q ? `Look at my screen again: ${q}` : "Look at my screen again and tell me what's on it.";
}

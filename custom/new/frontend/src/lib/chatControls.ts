// Local change (2026-11-29, "Edit & regenerate"): edit a question you sent and get a new answer, or
// regenerate Jarvis's latest answer - like ChatGPT, Claude and Gemini. Both cut the chat back to
// that point and send the question again through the message box (InputArea), so the answer
// streams in the usual way.
import { apiFetch } from './api';
import { useAppStore } from './store';

function busy(): boolean {
  const s = useAppStore.getState();
  return s.streamState.isStreaming || !s.activeId;
}

/** A new answer to the question before this reply. */
export function regenerateReply(replyId: string): void {
  if (busy()) return;
  const s = useAppStore.getState();
  const i = s.messages.findIndex((m) => m.id === replyId);
  const question = i > 0 ? s.messages[i - 1] : null;
  if (!question || question.role !== 'user') return;
  s.truncateMessages(s.activeId!, i - 1);
  s.requestResend(question.content, question.apiContent);
}

/** The answer to a question card (an option's title, or the user's own words), sent like a typed message. */
export function answerCard(text: string): void {
  if (busy() || !text.trim()) return;
  useAppStore.getState().requestResend(text.trim());
}

/** A question handed over by the memory map page (2027-01-01, "Ask Jarvis" and "Quiz me"): asked once, in a new chat. */
export function takeHandedQuestion(): void {
  const raw = sessionStorage.getItem('jarvis-ask');
  if (!raw) return;
  sessionStorage.removeItem('jarvis-ask');
  try {
    const q = JSON.parse(raw);
    if (typeof q.content !== 'string' || !q.content.trim() || !(Date.now() - q.at < 120_000)) return;
    const s = useAppStore.getState();
    s.startNewChat();
    s.requestResend(q.content, typeof q.apiContent === 'string' ? q.apiContent : undefined);
  } catch { /* not a question */ }
}

/** Replace a question you sent and answer it again (later messages are dropped). */
export function editQuestion(messageId: string, newText: string): void {
  const text = newText.trim();
  if (busy() || !text) return;
  const s = useAppStore.getState();
  const i = s.messages.findIndex((m) => m.id === messageId);
  if (i < 0 || s.messages[i].role !== 'user') return;
  s.truncateMessages(s.activeId!, i);
  s.requestResend(text);
}

/** After the first answer in a new chat, ask Jarvis for a short title (unless the chat was renamed). */
export async function autoTitle(conversationId: string): Promise<void> {
  const s = useAppStore.getState();
  const conv = s.conversations.find((c) => c.id === conversationId);
  if (!conv || conv.autoTitled || conv.titleEdited) return;
  // the open chat's own messages are the up-to-date ones (the list's copy may lag behind)
  const msgs = s.activeId === conversationId ? s.messages : conv.messages;
  const q = msgs.find((m) => m.role === 'user');
  const a = msgs.find((m) => m.role === 'assistant' && m.content.trim());
  if (!q || !a) return;
  try {
    const r = await apiFetch('/v1/command/title', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question: q.content, answer: a.content }),
    });
    const { title } = r.ok ? await r.json() : { title: '' };
    if (title) useAppStore.getState().setAutoTitle(conversationId, title);
  } catch { /* keep the first words of the question as the title */ }
}

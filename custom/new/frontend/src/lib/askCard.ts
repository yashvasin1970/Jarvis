// Local change (2026-12-25, "when jarvis wants have multiple options and want my opinion make him ask like this"):
// a question with options A, B, C at the end of an answer. In the answer it is a small block of plain text
// (written and checked by server/ask_card.py):
//   ```ask
//   Can I close the frozen program?
//   A. Yes, close it (recommended)
//   Only the frozen program is closed.
//   B. No, I'll do it
//   ```

export interface AskOption { title: string; detail: string; best: boolean }
export interface AskCardData { question: string; options: AskOption[] }

const BLOCK = /[ \t]*```[ \t]*ask\b[^\n]*(?:\n([\s\S]*?))?(\n[ \t]*```|$)/i;
const OPTION = /^\s*([A-H])[.)]\s+(\S.*)$/;
const BEST = /\s*\(recommended\)\s*$/i;

// 2027-01-01 ("Quiz me"): models put the right answer at A nearly every time, and the line under an option gives it away.
// A card that asks "Question 1 of 5: ..." is a quiz: no hints, and the options in another order (always the same one for
// the same question). The answer goes back as the option's words, so the letters don't matter to Jarvis.
export const isQuiz = (question: string) => /^\W*question\s*\d+\b/i.test(question);
export function quizOrder(question: string, options: AskOption[]): AskOption[] {
  let h = 2166136261;
  for (const c of question) h = Math.imul(h ^ c.charCodeAt(0), 16777619) >>> 0;
  const plain = options.map((o) => ({ title: o.title, detail: '', best: false }));
  const last = (o: AskOption) => /\b(all|none|both|neither|either)\b.*\b(above|these|them)\b/i.test(o.title);
  const mixed = plain.filter((o) => !last(o));
  for (let i = mixed.length - 1; i > 0; i--) {
    h = (Math.imul(h, 1664525) + 1013904223) >>> 0;
    const j = Math.floor((h / 4294967296) * (i + 1));
    [mixed[i], mixed[j]] = [mixed[j], mixed[i]];
  }
  return [...mixed, ...plain.filter(last)];
}

/** A quiz question written as plain text instead of a card: made into one, so that it can be clicked and is mixed too. */
const QUIZ = /(^|\n)[ \t*_#]*(question\s+\d+\s+of\s+\d+\b[^\n]*(?:\n(?![ \t*_-]*A[.)])[^\n]*){0,6}(?:\s*\n[ \t*_-]*[A-D][.)][^\n]*){4})/i;
const asCard = (text: string) => (BLOCK.test(text) ? text : text.replace(QUIZ, (_, gap: string, body: string) => `${gap}\`\`\`ask\n${body.replace(/[*_]{2}/g, '').replace(/^[ \t]*[-*][ \t]+/gm, '').replace(/\n\s*\n/g, '\n')}\n\`\`\``));

/** "B" typed or said to a quiz card: the words at B as they are shown (Jarvis knows another order). */
export function quizAnswer(text: string, lastReply: string | undefined): string {
  const m = /^\W*(?:(?:i(?:'d)? (?:think|say|choose|pick|guess)|it'?s|it is|option|answer|the answer is|letter)\s+)*([a-h])\W*$/i.exec(text);
  const card = m && lastReply ? splitAsk(lastReply).card : null;
  return (m && card && isQuiz(card.question) && card.options[m[1].toLowerCase().charCodeAt(0) - 97]?.title) || text;
}

export function parseAsk(body: string): AskCardData | null {
  const head: string[] = [];
  const options: AskOption[] = [];
  for (const line of body.trim().split(/\r?\n/)) {
    const m = OPTION.exec(line);
    if (m && m[1] === String.fromCharCode(65 + options.length)) {
      options.push({ title: m[2].replace(BEST, '').trim(), detail: '', best: BEST.test(m[2]) });
    } else if (options.length) {
      const o = options[options.length - 1];
      o.detail = `${o.detail} ${line.trim()}`.trim();
    } else head.push(line.trim());
  }
  const question = head.join(' ').trim();
  return question && options.length > 1 ? { question, options: isQuiz(question) ? quizOrder(question, options) : options } : null;
}

/** The answer without its card, and the card (null while it is still being written). */
export function splitAsk(written: string): { rest: string; card: AskCardData | null } {
  const text = asCard(written);
  const m = BLOCK.exec(text);
  if (!m) return { rest: text, card: null };
  const card = m[2] ? parseAsk(m[1] ?? '') : null;
  const before = text.slice(0, m.index), after = text.slice(m.index + m[0].length);
  // a finished block that isn't a proper card is shown as normal text
  const middle = m[2] && !card ? (m[1] ?? '').trim() : '';
  return { rest: [before, middle, after].map((s) => s.trim()).filter(Boolean).join('\n\n'), card };
}

/** The same answer in normal sentences: for copying, reading aloud and the small answer window. */
export function askAsText(text: string): string {
  const { rest, card } = splitAsk(text);
  if (!card) return rest;
  const lines = card.options.map((o, i) =>
    `${String.fromCharCode(65 + i)}: ${o.title}${o.best ? ' (recommended)' : ''}${/[.!?]$/.test(o.title) ? '' : '.'}${o.detail ? ` ${o.detail}` : ''}`);
  return [rest, card.question, lines.join('\n')].filter(Boolean).join('\n\n');
}

/** Which option the user's next message was: its number, -1 for something else, null when there is none yet. */
export function chosenOption(card: AskCardData, reply: string | undefined): number | null {
  if (reply === undefined) return null;
  const said = reply.trim().toLowerCase().replace(/[.!]+$/, '');
  return card.options.findIndex((o, i) => {
    const title = o.title.toLowerCase().replace(/[.!]+$/, '');
    return said === title || said === String.fromCharCode(97 + i) || said === `option ${String.fromCharCode(97 + i)}`;
  });
}

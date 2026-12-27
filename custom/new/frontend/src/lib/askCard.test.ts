import { describe, expect, it } from 'vitest';
import { askAsText, chosenOption, parseAsk, splitAsk } from './askCard';
import { toSpeakableText } from './message-text';

const BLOCK = '```ask\nCan I close the frozen program? The autopilot waits.\nA. Yes, close it (recommended)\nOnly the frozen program is closed.\nB. No, I\'ll do it\n```';

describe('question cards', () => {
  it('reads the question, the options and his own pick', () => {
    const { rest, card } = splitAsk(`I looked at it.\n\n${BLOCK}`);
    expect(rest).toBe('I looked at it.');
    expect(card).toEqual({
      question: 'Can I close the frozen program? The autopilot waits.',
      options: [
        { title: 'Yes, close it', detail: 'Only the frozen program is closed.', best: true },
        { title: "No, I'll do it", detail: '', best: false },
      ],
    });
  });

  it('hides a card that is still being written', () => {
    for (const part of ['```ask', '```ask\nCan I', '```ask\nCan I close it?\nA. Yes\nB. N']) {
      expect(splitAsk(`Hello.\n\n${part}`)).toEqual({ rest: 'Hello.', card: null });
    }
  });

  it('leaves other code blocks alone and shows a broken card as text', () => {
    const code = 'Run this:\n\n```bash\nask me\n```';
    expect(splitAsk(code)).toEqual({ rest: code, card: null });
    expect(splitAsk('```ask\nOnly a question?\n```')).toEqual({ rest: 'Only a question?', card: null });
    expect(parseAsk('Q?\nA. One')).toBeNull();
  });

  it('is read aloud and copied in normal sentences', () => {
    const text = askAsText(`I looked at it.\n\n${BLOCK}`);
    expect(text).toBe("I looked at it.\n\nCan I close the frozen program? The autopilot waits.\n\nA: Yes, close it (recommended). Only the frozen program is closed.\nB: No, I'll do it.");
    expect(toSpeakableText(`I looked at it.\n\n${BLOCK}`)).toContain('Can I close the frozen program?');
  });

  it('knows which option was chosen', () => {
    const card = splitAsk(BLOCK).card!;
    expect(chosenOption(card, undefined)).toBeNull();
    expect(chosenOption(card, 'Yes, close it')).toBe(0);
    expect(chosenOption(card, 'b')).toBe(1);
    expect(chosenOption(card, 'wait an hour')).toBe(-1);
  });
});

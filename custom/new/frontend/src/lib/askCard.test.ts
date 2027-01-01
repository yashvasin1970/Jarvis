import { describe, expect, it } from 'vitest';
import { askAsText, chosenOption, parseAsk, quizAnswer, splitAsk } from './askCard';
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

  it('gives nothing away in a quiz', () => {
    const quiz = (n: number) => parseAsk(`Question ${n} of 5: What is it?\nA. Right (recommended)\nBecause it is.\nB. Wrong one\nC. Wrong two\nD. All of the above`)!;
    const at = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => quiz(n).options.findIndex((o) => o.title === 'Right'));
    expect(new Set(at).size).toBeGreaterThan(1);
    expect(quiz(3)).toEqual(quiz(3));
    for (const o of quiz(1).options) expect(o).toMatchObject({ detail: '', best: false });
    expect(quiz(1).options.map((o) => o.title).sort()).toEqual(['All of the above', 'Right', 'Wrong one', 'Wrong two']);
    expect(quiz(1).options[3].title).toBe('All of the above');
  });

  it('makes a card of a quiz question written as plain text', () => {
    for (const plain of ['Right. Score: 1 of 1.\n\nQuestion 2 of 5: What is it?\n\nA. One\nB. Two\nC. Three\nD. Four', 'Right. Score: 1 of 1.\n\n**Question 2 of 5:** What is it?\n\n**A.** One\n\n**B.** Two\n\n**C.** Three\n\n**D.** Four']) {
      const { rest, card } = splitAsk(plain);
      expect(rest).toBe('Right. Score: 1 of 1.');
      expect(card!.question).toBe('Question 2 of 5: What is it?');
      expect(card!.options.map((o) => o.title).sort()).toEqual(['Four', 'One', 'Three', 'Two']);
    }
    expect(splitAsk('Plans:\nA. One\nB. Two\nC. Three\nD. Four').card).toBeNull();
  });

  it('takes a letter as the option shown there', () => {
    const block = '```ask\nQuestion 2 of 5: What is it?\nA. One\nB. Two\nC. Three\n```';
    const shown = splitAsk(block).card!.options.map((o) => o.title);
    expect(quizAnswer('b', block)).toBe(shown[1]);
    expect(quizAnswer('I think C.', block)).toBe(shown[2]);
    expect(quizAnswer('because of B', block)).toBe('because of B');
    expect(quizAnswer('b', BLOCK)).toBe('b');
    expect(quizAnswer('b', undefined)).toBe('b');
  });

  it('knows which option was chosen', () => {
    const card = splitAsk(BLOCK).card!;
    expect(chosenOption(card, undefined)).toBeNull();
    expect(chosenOption(card, 'Yes, close it')).toBe(0);
    expect(chosenOption(card, 'b')).toBe(1);
    expect(chosenOption(card, 'wait an hour')).toBe(-1);
  });
});

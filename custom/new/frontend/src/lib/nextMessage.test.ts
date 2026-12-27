import { afterEach, describe, expect, it, vi } from 'vitest';
import { alike, habit, nextMessage, type Said } from './nextMessage';

const at = (day: number, h: number, m = 0) => new Date(2026, 11, day, h, m).getTime();
const NOW = at(25, 19, 5);

describe('the suggestion on the empty home page', () => {
  it('knows the same request in other words', () => {
    expect(alike("check if today's videos went public", "did today's videos go public")).toBe(true);
    expect(alike('explain pointers in c', 'explain arrays in c')).toBe(false);
    expect(alike('brief me', 'Brief me')).toBe(true);
  });
  it('gives back a habit in the words used last', () => {
    const said: Said[] = [{ at: at(22, 18, 58), text: "did today's videos go public" }, { at: at(24, 19, 2), text: "check if today's videos went public" },
      { at: at(24, 6, 31), text: 'brief me' }, { at: at(23, 6, 29), text: 'brief me' }, { at: at(23, 16, 10), text: 'explain pointers in c' }];
    expect(habit(said, NOW)).toBe("check if today's videos went public");
    expect(habit(said, at(25, 6, 20))).toBe('brief me');
    expect(habit(said, at(25, 13, 0))).toBe('');
  });
  it('says nothing when it was asked today already, only once, or long ago', () => {
    const two = [{ at: at(23, 19), text: 'show my deadlines' }, { at: at(24, 19), text: 'show my deadlines' }];
    expect(habit([...two, { at: at(25, 18, 50), text: 'show my deadlines' }], NOW)).toBe('');
    expect(habit(two.slice(1), NOW)).toBe('');
    expect(habit(two.map((s) => ({ ...s, at: s.at - 30 * 86_400_000 })), NOW)).toBe('');
    expect(habit(two, NOW)).toBe('show my deadlines');
  });
  it('works around midnight', () => {
    expect(habit([{ at: at(23, 23, 50), text: 'lock my phone' }, { at: at(24, 0, 20), text: 'lock my phone' }], at(26, 0, 5))).toBe('lock my phone');
  });
  it('never brings back something that sends, buys or deletes, a link or an attachment', () => {
    for (const text of ['delete my downloads', 'send good night to mom', 'buy milk online', 'open https://x.com now', '\u{1F4CE} notes.pdf'])
      expect(habit([{ at: at(23, 19), text }, { at: at(24, 19), text }], NOW)).toBe('');
  });
});

describe('the suggestion after an answer', () => {
  afterEach(() => vi.unstubAllGlobals());
  it('sends the last messages and gives the text back', async () => {
    const f = vi.fn(async (_url: string, _init: RequestInit) => new Response(JSON.stringify({ text: 'will it rain tomorrow' }), { status: 200 }));
    vi.stubGlobal('fetch', f);
    const chat = Array.from({ length: 12 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `m${i}` }));
    expect(await nextMessage(chat)).toBe('will it rain tomorrow');
    const body = JSON.parse(String(f.mock.calls[0][1].body));
    expect(body.messages).toHaveLength(8);
    expect(body.messages[7]).toEqual({ role: 'assistant', content: 'm11' });
  });
  it('is quiet when the server is not there', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 404 })));
    expect(await nextMessage([{ role: 'assistant', content: 'x' }])).toBe('');
  });
});

import { describe, expect, it, vi } from 'vitest';
vi.mock('../../lib/store', () => ({ useAppStore: () => 0 }));
import { formatElapsed, phaseLabel } from './AnswerTimer';

describe('answer timer', () => {
  it('counts tenths, then minutes', () => {
    expect(formatElapsed(0)).toBe('0.0s');
    expect(formatElapsed(4260)).toBe('4.2s');
    expect(formatElapsed(59_990)).toBe('59.9s');
    expect(formatElapsed(60_000)).toBe('1:00');
    expect(formatElapsed(125_900)).toBe('2:05');
  });
  it('says what he is doing in plain words', () => {
    expect(phaseLabel('Generating...', false)).toBe('Thinking');
    expect(phaseLabel('Checking the weather...', false)).toBe('Checking the weather');
    expect(phaseLabel('', true)).toBe('Writing');
    expect(phaseLabel(undefined, false)).toBe('Thinking');
  });
});

import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
vi.mock('../../lib/chatControls', () => ({ answerCard: vi.fn() }));
vi.mock('../../hooks/useSpeech', () => ({ useSpeech: () => ({ state: 'idle', available: true, error: null }) }));
import { AskCard } from './AskCard';

const card = {
  question: 'Can I close the frozen program?',
  options: [
    { title: 'Yes, close it', detail: 'Only that program is closed.', best: true },
    { title: "No, I'll do it", detail: '', best: false },
  ],
};

describe('AskCard', () => {
  it('shows the question, lettered options, his pick and a field for something else', () => {
    const html = renderToStaticMarkup(<AskCard card={card} active />);
    expect(html).toContain('Can I close the frozen program?');
    expect(html).toContain('Only that program is closed.');
    expect(html.match(/Recommended/g)).toHaveLength(1);
    expect(html).toContain('>A<');
    expect(html).toContain('>B<');
    expect(html).toContain('>C<');
    expect(html).toContain('placeholder="Something else"');
    expect(html).toContain('aria-label="Say your answer"');
  });

  it('can no longer be pressed once it is answered, and shows the answer', () => {
    const html = renderToStaticMarkup(<AskCard card={card} active={false} reply="Yes, close it" />);
    expect(html.match(/disabled=""/g)).toHaveLength(2);
    expect(html).toContain('data-chosen="true"');
    expect(html).not.toContain('Something else');
    expect(renderToStaticMarkup(<AskCard card={card} active={false} reply="wait an hour" />)).toContain('wait an hour');
  });
});

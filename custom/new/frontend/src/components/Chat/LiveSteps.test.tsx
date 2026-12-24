import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
vi.mock('../../lib/store', () => ({ useAppStore: () => undefined }));
import { LiveSteps, StepList } from './LiveSteps';

describe('live steps', () => {
  it('shows every step with its state, and tools nobody planned in plain words', () => {
    const html = renderToStaticMarkup(
      <StepList steps={[
        { text: 'Check the battery', status: 'done' },
        { text: '', tool: 'get_weather', status: 'active' },
        { text: 'Write the list', status: 'pending' },
      ]} />,
    );
    expect(html).toContain('Check the battery');
    expect(html).toContain('Checking the weather');
    expect(html.match(/aria-current/g)).toHaveLength(1);
    expect(html).toMatch(/is-done.*is-active.*is-pending/s);
  });
  it('shows nothing without steps', () => {
    expect(renderToStaticMarkup(<LiveSteps />)).toBe('');
  });
});

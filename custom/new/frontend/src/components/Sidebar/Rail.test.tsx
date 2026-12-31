import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

vi.hoisted(() => {   // the tests run without a browser
  const nothing = () => {};
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: nothing, removeItem: nothing });
  vi.stubGlobal('window', { innerWidth: 1200, location: { pathname: '/', search: '', hash: '', href: '/' }, addEventListener: nothing, removeEventListener: nothing,
    matchMedia: () => ({ matches: false, addEventListener: nothing, removeEventListener: nothing }), setTimeout, clearTimeout, setInterval, clearInterval });
});
import { Rail } from './Rail';
import { HOME_STYLES } from '../../lib/command';

const show = (at: string) => renderToStaticMarkup(<MemoryRouter initialEntries={[at]}><Rail /></MemoryRouter>);

describe('the bar with the places', () => {
  it('names every place and marks the one you are in', () => {
    const html = show('/command');
    for (const place of ['Chat', 'Today', 'Memory', 'Apps', 'Skills', 'More', 'Settings']) expect(html).toContain(`<span>${place}</span>`);
    expect(html.match(/aria-current="page"/g)).toHaveLength(1);
    expect(html).toMatch(/aria-current="page"[^>]*>(?:(?!<\/button>).)*<span>Today<\/span>/);
  });
  it('starts everybody on the simple home and keeps the other two', () => {
    expect(HOME_STYLES.map(([key]) => key)).toEqual(['simple', 'hud', 'classic']);
  });
});

// Local change (2026-12-31, "everything is clogged in the same place"): the places you can go have their own slim
// bar on the left edge that is always there; the chats have their own column beside it (Sidebar.tsx). The technical
// pages and the kind of home screen are in the menu behind "More"; light or dark is in Settings.
import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import {
  BarChart3, Bot, Brain, Check, Database, Ellipsis, MessageCircle, Plug, Rocket, ScrollText, Settings, Sparkles, Sunrise,
} from 'lucide-react';
import { JarvisMark } from '../JarvisMark';
import { useAppStore } from '../../lib/store';
import { HOME_STYLES, useHomeStyle } from '../../lib/command';

type Place = { label: string; icon: typeof Brain; to: string; title: string; server?: boolean };

export const PLACES: Place[] = [
  { label: 'Chat', icon: MessageCircle, to: '/', title: 'Talk to Jarvis' },
  { label: 'Today', icon: Sunrise, to: '/command', title: 'Command center: top actions, weather, calendar, email, news, PC' },
  { label: 'Memory', icon: Brain, to: '/memory-map', title: 'Everything Jarvis remembers about you, as a map', server: true },
  { label: 'Apps', icon: Plug, to: '/apps', title: 'Connect other apps to Jarvis with one click or one key', server: true },
  { label: 'Skills', icon: Sparkles, to: '/skills', title: 'Saved know-how Jarvis follows for certain tasks', server: true },
];
const MORE_PAGES = [
  { to: '/dashboard', icon: BarChart3, label: 'Dashboard' },
  { to: '/data-sources', icon: Database, label: 'Data sources' },
  { to: '/agents', icon: Bot, label: 'Agents' },
  { to: '/logs', icon: ScrollText, label: 'Logs' },
  { to: '/get-started', icon: Rocket, label: 'Get started' },
];

export function Rail() {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [more, setMore] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const home = useHomeStyle();

  useEffect(() => {
    if (!more) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setMore(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMore(false); };
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc);
    return () => { window.removeEventListener('mousedown', away); window.removeEventListener('keydown', esc); };
  }, [more]);

  const go = (to: string, server = false) => {
    setMore(false);
    if (server) { window.location.href = to; return; }
    navigate(to);
    if (window.innerWidth < 768) useAppStore.getState().setSidebarOpen(false);
  };

  return (
    <nav className="jv-rail" aria-label="Places">
      <button type="button" className="jv-rail-mark" onClick={() => go('/')} title="Jarvis" aria-label="Jarvis: back to the chat">
        <JarvisMark size={28} />
      </button>
      {PLACES.map(({ label, icon: Icon, to, title, server }) => (
        <button type="button" key={to} className="jv-place" title={title} aria-current={pathname === to ? 'page' : undefined} onClick={() => go(to, server)}>
          <Icon size={20} strokeWidth={1.8} />
          <span>{label}</span>
        </button>
      ))}
      <span className="flex-1" />
      <div ref={box} className="contents">
        <button type="button" className="jv-place" onClick={() => setMore(!more)} aria-expanded={more} aria-haspopup="menu"
          data-on={more || MORE_PAGES.some((p) => p.to === pathname) || undefined} title="Other pages and the home screen">
          <Ellipsis size={20} strokeWidth={1.8} />
          <span>More</span>
        </button>
        {more && (
          <div className="jv-more" role="menu">
            {MORE_PAGES.map(({ to, icon: Icon, label }) => (
              <button type="button" role="menuitem" key={to} onClick={() => go(to)}><Icon size={16} /> {label}</button>
            ))}
            <p>Home screen</p>
            {HOME_STYLES.map(([key, label]) => (
              <button type="button" role="menuitemradio" aria-checked={home.style === key} key={key} onClick={() => { home.setStyle(key); go('/'); }}>
                <Check size={16} className={home.style === key ? '' : 'invisible'} /> {label}
              </button>
            ))}
          </div>
        )}
      </div>
      <button type="button" className="jv-place" aria-current={pathname === '/settings' ? 'page' : undefined} onClick={() => go('/settings')} title="Settings">
        <Settings size={20} strokeWidth={1.8} />
        <span>Settings</span>
      </button>
    </nav>
  );
}

// Local change (2026-12-06, "can u make jarvis change himself"): the user's own quick buttons on the
// chat home screen. Jarvis adds/removes them with his change_myself tool (after the user's Apply click);
// they live in OpenJarvis\data\quick-buttons.json and come from GET /v1/self/buttons. A click sends
// the button's message as if the user had typed it.
import { useEffect, useState } from 'react';
import { apiFetch } from '../../lib/api';
import { useAppStore } from '../../lib/store';

type QuickButton = { label: string; message: string };

export function QuickButtons({ bare = false }: { bare?: boolean } = {}) {
  const [buttons, setButtons] = useState<QuickButton[]>([]);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await apiFetch('/v1/self/buttons');
        if (r.ok && alive) setButtons(((await r.json()).buttons ?? []) as QuickButton[]);
      } catch { /* server starting: try again on the next load */ }
    };
    void load();
    const t = window.setInterval(load, 30000);   // a button Jarvis just added shows up by itself
    return () => { alive = false; window.clearInterval(t); };
  }, []);
  if (!buttons.length) return null;
  return (
    <div className={bare ? 'contents' : 'quick-buttons'} aria-label="Your quick buttons">
      {buttons.map((b) => (
        <button type="button" key={b.label} className="quick-button" title={b.message}
          onClick={() => useAppStore.getState().requestResend(b.message, b.message)}>
          {b.label}
        </button>
      ))}
    </div>
  );
}

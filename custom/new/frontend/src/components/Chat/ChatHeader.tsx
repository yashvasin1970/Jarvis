import { useNavigate } from 'react-router';
import { ChevronDown, Loader2, PanelLeft, SquarePen } from 'lucide-react';
import { useAppStore } from '../../lib/store';
import { prettyModel } from '../../lib/model-name';

// Local change (2026-11-25, UI redesign): a slim top bar like ChatGPT's and Gemini's - the AI
// model picker on the left (it opens the same model list as Ctrl+K), plus "show sidebar" and
// "new chat" when the sidebar is hidden. The right end stays free for the approvals bell.

export function ChatHeader() {
  const navigate = useNavigate();
  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  const toggleSidebar = useAppStore((s) => s.toggleSidebar);
  const selectedModel = useAppStore((s) => s.selectedModel);
  const serverInfo = useAppStore((s) => s.serverInfo);
  const modelLoading = useAppStore((s) => s.modelLoading);
  const setCommandPaletteOpen = useAppStore((s) => s.setCommandPaletteOpen);
  const startNewChat = useAppStore((s) => s.startNewChat);

  const newChat = () => {
    startNewChat();
    navigate('/');
  };
  const model = selectedModel || serverInfo?.model || '';
  const iconButton =
    'p-2 rounded-xl cursor-pointer transition-colors text-[var(--color-text-secondary)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-tertiary)]';

  return (
    <header className="h-14 shrink-0 flex items-center gap-1 pl-3 pr-14 relative z-20">
      {!sidebarOpen && (
        <>
          <button type="button" onClick={toggleSidebar} className={iconButton} title="Show the sidebar" aria-label="Show the sidebar">
            <PanelLeft size={19} />
          </button>
          <button type="button" onClick={newChat} className={iconButton} title="New chat" aria-label="New chat">
            <SquarePen size={18} />
          </button>
        </>
      )}
      <button
        type="button"
        onClick={() => setCommandPaletteOpen(true)}
        className="flex items-center gap-1.5 h-10 px-3 rounded-xl cursor-pointer transition-colors hover:bg-[var(--color-bg-tertiary)] min-w-0"
        title={`${model || 'No model'} - click to choose another AI model (Ctrl+K)`}
      >
        {modelLoading && <Loader2 size={15} className="animate-spin shrink-0" style={{ color: 'var(--color-accent)' }} />}
        <span className="jarvis-model truncate">{model ? prettyModel(model) : 'Choose a model'}</span>
        <ChevronDown size={16} className="shrink-0" style={{ color: 'var(--color-text-tertiary)' }} />
      </button>
    </header>
  );
}

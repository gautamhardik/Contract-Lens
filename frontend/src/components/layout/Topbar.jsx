import { Search, Plus, Eraser, WifiOff } from 'lucide-react';

const TITLES = {
  chat: { title: 'Ask', hint: 'Question your contracts' },
  viewer: { title: 'Documents', hint: 'Read the source, page by page' },
  portfolio: { title: 'Portfolio', hint: 'Everything across your agreements' },
};

export default function Topbar({ activeTab, contractsCount, apiDown, waiting = false, onOpenPalette, onNewChat, onResetWorkspace }) {
  const meta = TITLES[activeTab] || TITLES.chat;
  return (
    <header className="topbar">
      <div className="topbar__title">
        <h1>{meta.title}</h1>
        <span className="topbar__hint">{meta.hint}</span>
      </div>

      <button className="topbar__search field" onClick={onOpenPalette} aria-label="Search contracts and commands">
        <Search size={15} />
        <span>Search contracts, jump anywhere…</span>
        <span className="kbd">Ctrl</span>
        <span className="kbd">K</span>
      </button>

      <div className="topbar__actions">
        {apiDown ? (
          <span className="badge badge--danger" title="The API did not answer. Is the backend running?">
            <WifiOff size={12} /> Server unreachable
          </span>
        ) : (
          <span className="badge" title="Contracts loaded in this workspace">
            <span className="dot" style={{ color: contractsCount ? 'var(--signal-success)' : 'var(--text-faint)' }} />
            {waiting ? 'Loading' : `${contractsCount} ${contractsCount === 1 ? 'contract' : 'contracts'}`}
          </span>
        )}
        {onResetWorkspace && (
          <button className="icon-btn icon-btn--danger" onClick={onResetWorkspace} data-testid="clear-corpus-btn"
            title="Remove every contract from the workspace" aria-label="Clear workspace">
            <Eraser size={16} />
          </button>
        )}
        <button className="btn btn--ghost btn--sm" onClick={onNewChat} data-testid="new-investigation-btn">
          <Plus size={14} /> New chat
        </button>
      </div>
    </header>
  );
}

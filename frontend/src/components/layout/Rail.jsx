import { motion } from 'motion/react';
import { BrandMark } from '../common/Brand';
import { MessagesSquare, FileText, PieChart, Sun, Moon, Command, KeyRound, ShieldCheck } from 'lucide-react';

const ITEMS = [
  { id: 'chat', label: 'Ask', icon: MessagesSquare },
  { id: 'viewer', label: 'Documents', icon: FileText },
  { id: 'portfolio', label: 'Portfolio', icon: PieChart },
];

/** Left icon rail: brand (back to the landing page), the three areas, and utilities. */
export default function Rail({ activeTab, onNavigate, theme, onToggleTheme, onOpenPalette, role, onEnterKey }) {
  return (
    <aside className="rail glass" aria-label="Main navigation">
      <button className="rail__brand brand" onClick={() => onNavigate('home')} title="Back to the start page" aria-label="ContractLens start page">
        <BrandMark />
      </button>

      <nav className="rail__nav">
        {ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeTab === item.id;
          return (
            <button
              key={item.id}
              className="rail__item"
              data-active={active}
              data-testid={`tab-${item.id}`}
              onClick={() => onNavigate(item.id)}
              aria-current={active ? 'page' : undefined}
            >
              {active && <motion.span layoutId="rail-pill" className="rail__pill" transition={{ type: 'spring', stiffness: 420, damping: 34 }} />}
              <Icon size={19} strokeWidth={active ? 2.2 : 1.8} />
              <span className="rail__label">{item.label}</span>
            </button>
          );
        })}
      </nav>

      <div className="rail__foot">
        <button className="icon-btn" onClick={onEnterKey} data-testid="access-key-btn"
          title={role === 'admin' ? 'Signed in with an admin key (click to change)' : 'Enter an admin key to add or remove contracts'}
          aria-label={role === 'admin' ? 'Admin key active; change key' : 'Enter an admin key'}>
          {role === 'admin' ? <ShieldCheck size={17} color="var(--signal-success)" /> : <KeyRound size={17} />}
        </button>
        <button className="icon-btn" onClick={onOpenPalette} title="Search and commands (Ctrl K)" aria-label="Open command palette">
          <Command size={17} />
        </button>
        <button className="icon-btn" onClick={onToggleTheme} data-testid="theme-toggle-btn"
          title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'} aria-label="Toggle colour theme">
          {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
        </button>
      </div>
    </aside>
  );
}

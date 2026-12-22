import { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  Search, MessagesSquare, FileText, PieChart, Home, Sun, Moon, Plus, CornerDownLeft, Sparkles,
} from 'lucide-react';
import { EASE, prettyName, useFocusTrap } from '../../lib/ui';

const QUESTIONS = [
  'What are the payment terms across these contracts?',
  'Which contracts renew automatically, and what notice is needed?',
  'What changed in the latest amendment?',
  'Which governing laws apply?',
];

/** Ctrl/Cmd+K: jump to an area, open a contract, or ask a question. */
export default function CommandPalette({ open, onClose, contracts, theme, onNavigate, onOpenContract, onAsk, onToggleTheme, onNewChat }) {
  const [query, setQuery] = useState('');
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef(null);
  const listRef = useRef(null);
  const boxRef = useRef(null);
  useFocusTrap(boxRef, open);

  useEffect(() => {
    if (open) {
      setQuery('');
      setCursor(0);
      // Wait for the panel to mount before focusing.
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const match = (text) => !q || text.toLowerCase().includes(q);
    const go = [
      { id: 'go-chat', label: 'Ask a question', icon: MessagesSquare, run: () => onNavigate('chat') },
      { id: 'go-viewer', label: 'Documents', icon: FileText, run: () => onNavigate('viewer') },
      { id: 'go-portfolio', label: 'Portfolio', icon: PieChart, run: () => onNavigate('portfolio') },
      { id: 'go-home', label: 'Start page', icon: Home, run: () => onNavigate('home') },
    ].filter((i) => match(i.label));
    const actions = [
      { id: 'new-chat', label: 'New conversation', icon: Plus, run: onNewChat },
      { id: 'theme', label: theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode', icon: theme === 'dark' ? Sun : Moon, run: onToggleTheme },
    ].filter((i) => match(i.label));
    const docs = contracts
      .filter((c) => match(`${c.filename} ${c.contract_type || ''} ${(c.parties || []).join(' ')}`))
      .slice(0, 8)
      .map((c) => ({
        id: `doc-${c.document_id}`, label: prettyName(c.filename), meta: `${c.contract_type || 'Contract'} · ${c.page_count} pages`,
        icon: FileText, run: () => onOpenContract(c.document_id),
      }));
    const ask = QUESTIONS.filter(match).map((text, i) => ({ id: `q-${i}`, label: text, icon: Sparkles, run: () => onAsk(text) }));
    // Free text that matches nothing else can be sent straight to the assistant.
    if (q.length > 3) ask.unshift({ id: 'q-free', label: `Ask: “${query.trim()}”`, icon: Sparkles, run: () => onAsk(query.trim()) });
    return [
      { title: 'Go to', items: go },
      { title: 'Contracts', items: docs },
      { title: 'Ask', items: ask },
      { title: 'Actions', items: actions },
    ].filter((g) => g.items.length > 0);
  }, [query, contracts, theme, onNavigate, onOpenContract, onAsk, onToggleTheme, onNewChat]);

  const flat = useMemo(() => groups.flatMap((g) => g.items), [groups]);
  const active = Math.min(cursor, Math.max(0, flat.length - 1));

  const run = (item) => {
    onClose();
    item.run();
  };

  const onKeyDown = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setCursor((active + 1) % Math.max(1, flat.length));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setCursor((active - 1 + flat.length) % Math.max(1, flat.length));
    } else if (e.key === 'Enter' && flat[active]) {
      e.preventDefault();
      run(flat[active]);
    } else if (e.key === 'Escape') {
      onClose();
    }
  };

  useEffect(() => {
    listRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  let index = -1;
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="overlay overlay--top" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.16 }} onMouseDown={onClose}>
          <motion.div
            ref={boxRef}
            className="palette glass"
            role="dialog"
            aria-modal="true"
            aria-label="Search and commands"
            initial={{ opacity: 0, y: -14, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.98 }}
            transition={{ duration: 0.24, ease: EASE }}
            onMouseDown={(e) => e.stopPropagation()}
            onKeyDown={onKeyDown}
          >
            <div className="palette__input">
              <Search size={17} />
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setCursor(0);
                }}
                placeholder="Search contracts, or type a question…"
                aria-label="Search"
              />
              <span className="kbd">Esc</span>
            </div>
            <div className="palette__list" ref={listRef}>
              {flat.length === 0 && <p className="palette__empty">Nothing matches “{query}”.</p>}
              {groups.map((g) => (
                <div key={g.title} className="palette__group">
                  <div className="eyebrow">{g.title}</div>
                  {g.items.map((item) => {
                    index += 1;
                    const i = index;
                    const Icon = item.icon;
                    return (
                      <button key={item.id} className="palette__item" data-active={i === active} onMouseEnter={() => setCursor(i)} onClick={() => run(item)}>
                        <Icon size={16} />
                        <span className="truncate">{item.label}</span>
                        {item.meta && <span className="palette__meta truncate">{item.meta}</span>}
                        <CornerDownLeft size={13} className="palette__enter" />
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

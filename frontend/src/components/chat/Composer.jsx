import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { ArrowUp, Square, Layers, X, Check, Search } from 'lucide-react';
import { EASE, prettyName } from '../../lib/ui';

/**
 * The question box: a growing textarea, the contract scope picker, and send / stop.
 * An empty scope means "all contracts".
 */
export default function Composer({
  queryInput,
  setQueryInput,
  onSend,
  onStop,
  queryLoading,
  contracts = [],
  scopedContractIds = [],
  onToggleContractScope,
  onClearScope,
  autoFocus = false,
}) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const [filter, setFilter] = useState('');
  const rootRef = useRef(null);
  const textRef = useRef(null);
  const filterRef = useRef(null);
  const toggleRef = useRef(null);

  // Grow with the text, up to a limit.
  useEffect(() => {
    const el = textRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [queryInput]);

  useEffect(() => {
    if (autoFocus) textRef.current?.focus();
  }, [autoFocus]);

  useEffect(() => {
    if (!pickerOpen) return undefined;
    filterRef.current?.focus(); // the list opens above its button: move there
    const onDown = (e) => {
      if (rootRef.current && !rootRef.current.contains(e.target)) setPickerOpen(false);
    };
    const onKey = (e) => {
      if (e.key !== 'Escape') return;
      setPickerOpen(false);
      toggleRef.current?.focus();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [pickerOpen]);

  const canSend = queryInput.trim().length > 0 && !queryLoading;
  const scopeLabel = contracts.length === 0
    ? 'No contracts yet'
    : scopedContractIds.length === 0
      ? `All ${contracts.length} contracts`
      : `${scopedContractIds.length} of ${contracts.length}`;
  const shown = contracts.filter((c) => !filter || c.filename.toLowerCase().includes(filter.toLowerCase()));

  return (
    <div className="composer" ref={rootRef}>
      <AnimatePresence>
        {pickerOpen && (
          <motion.div
            className="scope glass"
            initial={{ opacity: 0, y: 10, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 6, scale: 0.98 }}
            transition={{ duration: 0.22, ease: EASE }}
            role="dialog"
            aria-label="Choose which contracts to search"
          >
            <div className="scope__head">
              <div className="field">
                <Search size={14} />
                <input ref={filterRef} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter contracts…" aria-label="Filter contracts" />
              </div>
              <button type="button" className="btn btn--ghost btn--sm" onClick={onClearScope} disabled={scopedContractIds.length === 0}>
                Search all
              </button>
            </div>
            <div className="scope__list">
              {shown.map((c) => {
                const selected = scopedContractIds.includes(c.document_id);
                return (
                  <button type="button" key={c.document_id} className="scope__item" data-selected={selected} aria-pressed={selected} onClick={() => onToggleContractScope(c.document_id)}>
                    <span className="scope__check">{selected && <Check size={12} strokeWidth={3} />}</span>
                    <span className="scope__name truncate">{prettyName(c.filename)}</span>
                    <span className="scope__meta mono">{c.contract_type || 'Contract'}</span>
                  </button>
                );
              })}
              {shown.length === 0 && <p className="muted scope__empty">No contracts match.</p>}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <form
        className="composer__box"
        data-loading={queryLoading}
        onSubmit={(e) => {
          e.preventDefault();
          if (canSend) onSend(e);
        }}
      >
        <textarea
          ref={textRef}
          rows={1}
          value={queryInput}
          onChange={(e) => setQueryInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              if (canSend) onSend(e);
            }
          }}
          placeholder={contracts.length === 0 ? 'Add a contract, then ask about it…' : 'Ask about payment terms, notice periods, what changed…'}
          aria-label="Your question"
          maxLength={2000}
        />
        <div className="composer__row">
          <button
            type="button"
            className="composer__scope"
            ref={toggleRef}
            aria-haspopup="dialog"
            data-testid="scope-picker-toggle-btn"
            data-active={scopedContractIds.length > 0}
            onClick={() => setPickerOpen(!pickerOpen)}
            aria-expanded={pickerOpen}
            disabled={contracts.length === 0}
          >
            <Layers size={14} />
            <span>{scopeLabel}</span>
          </button>

          <div className="composer__tokens">
            {scopedContractIds.slice(0, 3).map((id) => {
              const contract = contracts.find((c) => c.document_id === id);
              return (
                <span key={id} className="composer__token" data-testid="scoped-token-pill">
                  <span className="truncate">{contract ? prettyName(contract.filename) : id}</span>
                  <button type="button" onClick={() => onToggleContractScope(id)} aria-label={`Remove ${contract?.filename || id} from scope`}><X size={11} /></button>
                </span>
              );
            })}
            {scopedContractIds.length > 3 && <span className="composer__token">+{scopedContractIds.length - 3}</span>}
          </div>

          <span className="composer__hint"><span className="kbd">Enter</span> to send</span>

          {queryLoading ? (
            <button type="button" className="composer__send" data-stop="true" onClick={onStop} title="Stop" aria-label="Stop answering" data-testid="stop-query-button">
              <Square size={13} fill="currentColor" />
            </button>
          ) : (
            <button type="submit" className="composer__send" disabled={!canSend} title="Send" aria-label="Send question" data-testid="submit-query-button">
              <ArrowUp size={17} strokeWidth={2.4} />
            </button>
          )}
        </div>
      </form>
    </div>
  );
}

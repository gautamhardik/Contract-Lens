import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { KeyRound } from 'lucide-react';
import { EASE, useFocusTrap } from '../../lib/ui';

/**
 * Asks for an access key. `request`: { reason: 'admin' | 'access', resolve(key|null) } or null.
 * The key is kept in sessionStorage for this tab only (see config/api.js).
 */
export default function KeyDialog({ request, onClose }) {
  const [value, setValue] = useState('');
  const inputRef = useRef(null);
  const boxRef = useRef(null);
  useFocusTrap(boxRef, Boolean(request));

  useEffect(() => {
    if (!request) return undefined;
    setValue('');
    const t = setTimeout(() => inputRef.current?.focus(), 50);
    const onKey = (e) => {
      if (e.key === 'Escape') finish(null);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      clearTimeout(t);
      window.removeEventListener('keydown', onKey);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request]);

  const finish = (key) => {
    request?.resolve(key);
    onClose();
  };

  const admin = request?.reason === 'admin';
  return (
    <AnimatePresence>
      {request && (
        <motion.div className="overlay" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.18 }} onMouseDown={() => finish(null)}>
          <motion.form
            ref={boxRef}
            className="dialog glass"
            role="dialog"
            aria-modal="true"
            aria-labelledby="key-title"
            aria-describedby="key-body"
            initial={{ opacity: 0, y: 16, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.98 }}
            transition={{ duration: 0.28, ease: EASE }}
            onMouseDown={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              finish(value.trim() || null);
            }}
          >
            <span className="dialog__icon"><KeyRound size={20} /></span>
            <h2 id="key-title">{admin ? 'Admin key needed' : 'Access key needed'}</h2>
            <p id="key-body">
              {admin
                ? 'Adding, removing and clearing contracts is limited to the owner of this workspace. Enter an admin key to continue.'
                : 'This workspace is private. Enter your access key to continue.'}
            </p>
            <label className="sr-only" htmlFor="key-input">Access key</label>
            <div className="field keyfield">
            <input
              id="key-input"
              ref={inputRef}
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder="Paste your key"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              data-testid="access-key-input"
            />
            </div>
            <div className="dialog__actions">
              <button type="button" className="btn btn--ghost" onClick={() => finish(null)}>Cancel</button>
              <button type="submit" className="btn btn--primary" disabled={!value.trim()} data-testid="access-key-submit">Continue</button>
            </div>
          </motion.form>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { AlertTriangle, HelpCircle, Loader2 } from 'lucide-react';
import { EASE, useFocusTrap } from '../../lib/ui';

/**
 * One confirmation dialog for the whole app.
 * `request`: { title, body, confirmLabel, danger, onConfirm } or null.
 */
export default function ConfirmDialog({ request, onClose }) {
  const [busy, setBusy] = useState(false);
  const cancelRef = useRef(null);
  const boxRef = useRef(null);
  useFocusTrap(boxRef, Boolean(request));

  useEffect(() => {
    if (!request) return undefined;
    setBusy(false);
    cancelRef.current?.focus();
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [request, onClose]);

  const confirm = async () => {
    setBusy(true);
    try {
      await request.onConfirm();
    } finally {
      setBusy(false);
      onClose();
    }
  };

  return (
    <AnimatePresence>
      {request && (
        <motion.div className="overlay" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.18 }} onMouseDown={onClose}>
          <motion.div
            ref={boxRef}
            className="dialog glass"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="confirm-title"
            aria-describedby="confirm-body"
            initial={{ opacity: 0, y: 16, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.98 }}
            transition={{ duration: 0.28, ease: EASE }}
            onMouseDown={(e) => e.stopPropagation()}
          >
            <span className="dialog__icon" data-danger={Boolean(request.danger)}>
              {request.danger ? <AlertTriangle size={20} /> : <HelpCircle size={20} />}
            </span>
            <h2 id="confirm-title">{request.title}</h2>
            <p id="confirm-body">{request.body}</p>
            <div className="dialog__actions">
              <button ref={cancelRef} className="btn btn--ghost" onClick={onClose} disabled={busy}>Cancel</button>
              <button className={`btn ${request.danger ? 'btn--danger' : 'btn--primary'}`} onClick={confirm} disabled={busy} data-testid="confirm-dialog-ok">
                {busy && <Loader2 size={14} className="spin" />}
                {request.confirmLabel || 'Confirm'}
              </button>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

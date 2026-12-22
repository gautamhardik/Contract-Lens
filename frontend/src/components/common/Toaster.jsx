import { AnimatePresence, motion } from 'motion/react';
import { AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';
import { EASE } from '../../lib/ui';

const ICONS = { error: AlertTriangle, success: CheckCircle2, info: Info };

/** Short notices in the corner. `toasts`: [{ id, tone: 'error'|'success'|'info', message }]. */
export default function Toaster({ toasts, onDismiss }) {
  return (
    <div className="toaster" role="status" aria-live="polite">
      <AnimatePresence initial={false}>
        {toasts.map((t) => {
          const Icon = ICONS[t.tone] || Info;
          return (
            <motion.div
              key={t.id}
              className="toast glass"
              data-tone={t.tone}
              layout
              initial={{ opacity: 0, y: 12, scale: 0.97 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, x: 24 }}
              transition={{ duration: 0.25, ease: EASE }}
            >
              <Icon size={16} aria-hidden="true" />
              <span>{t.message}</span>
              <button className="icon-btn" onClick={() => onDismiss(t.id)} aria-label="Dismiss notice"><X size={14} /></button>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}

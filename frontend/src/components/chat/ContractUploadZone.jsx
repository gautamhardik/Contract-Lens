import { useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { UploadCloud, CheckCircle2, AlertCircle, Loader2, X } from 'lucide-react';
import { API_BASE, apiFetch } from '../../config/api';
import { EASE } from '../../lib/ui';

// Per-file limit; on Vercel set VITE_MAX_UPLOAD_MB=4 (function requests are capped at 4.5 MB).
const MAX_UPLOAD_MB = Number(import.meta.env.VITE_MAX_UPLOAD_MB) || 25;

/** Drag-and-drop (or click) upload. `variant="compact"` is a single row. */
export default function ContractUploadZone({ onUploadSuccess, variant = 'full' }) {
  const [isDragging, setIsDragging] = useState(false);
  const [progress, setProgress] = useState(null); // { done, total, name }
  const [status, setStatus] = useState(null); // { type: 'success' | 'error', message }
  const fileInputRef = useRef(null);
  const uploading = progress !== null;

  const processFiles = async (filesList) => {
    const pdfFiles = filesList.filter((f) => f.name.toLowerCase().endsWith('.pdf'));
    if (pdfFiles.length === 0) {
      setStatus({ type: 'error', message: 'Only PDF files can be added.' });
      return;
    }

    // One request per file: a hosted function accepts a limited request size and
    // run time, and one failed file then does not undo the others.
    const limit = MAX_UPLOAD_MB * 1024 * 1024;
    const toSend = pdfFiles.filter((f) => f.size <= limit);
    const errors = pdfFiles.filter((f) => f.size > limit).map((f) => `“${f.name}” is larger than ${MAX_UPLOAD_MB} MB.`);
    const done = [];

    setStatus(null);
    setProgress({ done: 0, total: toSend.length, name: toSend[0]?.name || '' });
    try {
      for (const [i, f] of toSend.entries()) {
        setProgress({ done: i, total: toSend.length, name: f.name });
        const formData = new FormData();
        formData.append('file', f);
        try {
          const response = await apiFetch(`${API_BASE}/api/contracts/upload`, { method: 'POST', body: formData });
          if (!response.ok) {
            const errorData = await response.json().catch(() => ({}));
            throw new Error(errorData.detail || `Upload failed with HTTP ${response.status}`);
          }
          const result = await response.json();
          done.push(result);
          if (onUploadSuccess) onUploadSuccess(result);
        } catch (err) {
          errors.push(`“${f.name}”: ${err.message || 'upload failed'}`);
        }
      }

      if (errors.length === 0 && done.length === 1) {
        const r = done[0];
        setStatus({ type: 'success', message: `Added “${r.filename}”: ${r.page_count} pages, ${r.obligations_extracted} obligations found.` });
      } else if (errors.length === 0) {
        setStatus({ type: 'success', message: `Added ${done.length} contracts. They are ready to question.` });
      } else {
        const ok = done.length ? `Added ${done.length} of ${pdfFiles.length}. ` : '';
        setStatus({ type: 'error', message: ok + errors.join(' ') });
      }
    } finally {
      setProgress(null);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const onDrop = (e) => {
    e.preventDefault();
    setIsDragging(false);
    if (!uploading && e.dataTransfer.files?.length) processFiles(Array.from(e.dataTransfer.files));
  };

  return (
    <div className="upload" data-variant={variant}>
      <div
        className="upload__zone"
        data-dragging={isDragging}
        data-busy={uploading}
        role="button"
        tabIndex={0}
        aria-label="Add contract PDFs"
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          setIsDragging(false);
        }}
        onDrop={onDrop}
        onClick={() => !uploading && fileInputRef.current?.click()}
        onKeyDown={(e) => {
          if ((e.key === 'Enter' || e.key === ' ') && !uploading) {
            e.preventDefault();
            fileInputRef.current?.click();
          }
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,application/pdf"
          multiple
          hidden
          data-testid="contract-upload-input"
          onChange={(e) => e.target.files?.length && processFiles(Array.from(e.target.files))}
        />
        <span className="upload__icon">
          {uploading ? <Loader2 size={18} className="spin" /> : <UploadCloud size={18} />}
        </span>
        <span className="upload__text">
          {uploading ? (
            <>
              <strong>Reading {progress.total > 1 ? `${progress.done + 1} of ${progress.total}` : 'your contract'}…</strong>
              <span className="truncate">{progress.name}</span>
            </>
          ) : (
            <>
              <strong>{isDragging ? 'Drop to add' : 'Add contracts'}</strong>
              <span>Drop PDFs here or click to choose · up to {MAX_UPLOAD_MB} MB each</span>
            </>
          )}
        </span>
        {uploading && <span className="upload__bar"><i /></span>}
      </div>

      <AnimatePresence>
        {status && (
          <motion.div
            className="upload__status"
            data-type={status.type}
            role={status.type === 'error' ? 'alert' : 'status'}
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.28, ease: EASE }}
          >
            {status.type === 'success' ? <CheckCircle2 size={15} /> : <AlertCircle size={15} />}
            <span>{status.message}</span>
            <button className="icon-btn" onClick={() => setStatus(null)} aria-label="Dismiss"><X size={14} /></button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

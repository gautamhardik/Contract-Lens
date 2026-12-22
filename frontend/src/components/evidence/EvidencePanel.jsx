import { useEffect } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { X, ArrowUpRight, FileText, MapPin } from 'lucide-react';
import { EASE, prettyName } from '../../lib/ui';

// US Letter in PDF points. Citations do not carry the page size, so the position
// sketch assumes this and is labelled as approximate.
const PAGE_W = 612;
const PAGE_H = 792;

function PageMap({ bbox }) {
  if (!bbox || bbox.x0 == null) return null;
  const clamp = (v) => Math.max(0, Math.min(100, v));
  const left = clamp((bbox.x0 / PAGE_W) * 100);
  const top = clamp((bbox.y0 / PAGE_H) * 100);
  const width = clamp(((bbox.x1 - bbox.x0) / PAGE_W) * 100);
  const height = Math.max(2.5, clamp(((bbox.y1 - bbox.y0) / PAGE_H) * 100));
  return (
    <div className="pagemap" aria-hidden="true">
      {Array.from({ length: 13 }, (_, i) => (
        <span key={i} className="pagemap__line" style={{ width: `${62 + ((i * 37) % 30)}%` }} />
      ))}
      <motion.span
        className="pagemap__hit"
        style={{ left: `${left}%`, top: `${top}%`, width: `${Math.max(width, 20)}%`, height: `${height}%` }}
        initial={{ opacity: 0, scale: 1.25 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.6, delay: 0.2, ease: EASE }}
      />
    </div>
  );
}

/** Side sheet showing the passage behind a citation, and where it sits on the page. */
export default function EvidencePanel({ citation, contracts = [], onClose, onOpenInViewer }) {
  // Escape closes the panel, unless a dialog on top of it is handling the key.
  useEffect(() => {
    if (!citation) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('[role="dialog"]')) onClose?.();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [citation, onClose]);

  const bbox = citation?.bounding_box || citation?.bbox;
  const contract = citation ? contracts.find((c) => c.document_id === citation.document_id) : null;
  const docName = prettyName(contract?.filename || citation?.filename || citation?.document_id || 'Contract');
  const section = citation ? [citation.section_number ? `§${citation.section_number}` : '', citation.section_title || citation.section_heading || ''].filter(Boolean).join(' ') : '';
  // PDF text keeps the line breaks of the printed page; join them for reading.
  const snippet = (citation?.snippet || citation?.raw_text || citation?.text || '').replace(/\s*\n\s*/g, ' ').trim();

  return (
    <AnimatePresence mode="wait">
      {citation && (
        <motion.aside
          key={citation.block_id || citation.source_chunk_id || 'evidence'}
          className="evidence glass"
          aria-label="Source passage"
          initial={{ opacity: 0, x: 40 }}
          animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0, x: 40 }}
          transition={{ duration: 0.36, ease: EASE }}
        >
          <header className="evidence__head">
            <div>
              <span className="eyebrow evidence__eyebrow">Source</span>
              <h2 className="truncate" title={docName}><FileText size={15} /> {docName}</h2>
            </div>
            <button className="icon-btn" onClick={onClose} title="Close" aria-label="Close source panel"><X size={17} /></button>
          </header>

          <div className="evidence__body">
            <div className="evidence__meta">
              {citation.page_number != null && <span className="badge badge--evidence">Page {citation.page_number}</span>}
              {section && <span className="badge truncate">{section}</span>}
            </div>

            <blockquote className="evidence__quote">{snippet || 'The text of this passage was not sent with the citation. Open the document to read it.'}</blockquote>

            {bbox && (
              <div className="evidence__where">
                <PageMap bbox={bbox} />
                <div>
                  <span className="eyebrow"><MapPin size={11} /> Where on the page</span>
                  <p>Roughly where this passage sits on page {citation.page_number}.</p>
                  <code className="mono">{[bbox.x0, bbox.y0, bbox.x1, bbox.y1].map((v) => Math.round(v)).join(' · ')}</code>
                </div>
              </div>
            )}

            <p className="evidence__note">
              This is the contract&rsquo;s own wording, copied from the PDF. Read it in context before relying on it.
            </p>
          </div>

          <footer className="evidence__foot">
            <button className="btn btn--primary" onClick={() => onOpenInViewer && onOpenInViewer(citation)} data-testid="open-in-viewer-btn">
              Open in document <ArrowUpRight size={15} />
            </button>
          </footer>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}

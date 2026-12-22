import { useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import {
  FileText, ZoomIn, ZoomOut, Search, Scale, CalendarDays, Banknote, Users,
  Trash2, GitCompareArrows, MessagesSquare, ArrowLeft, Loader2,
} from 'lucide-react';
import AmendmentDiff from '../../components/amendments/AmendmentDiff';
import { EASE, isAmendmentName, prettyName, scrollBehavior } from '../../lib/ui';

/** Text with every occurrence of `query` wrapped in <mark>. Builds elements, never HTML. */
function Highlighted({ text, query }) {
  if (!query) return text;
  const lower = text.toLowerCase();
  const needle = query.toLowerCase();
  const parts = [];
  let from = 0;
  let at = lower.indexOf(needle);
  while (at !== -1) {
    if (at > from) parts.push(text.slice(from, at));
    parts.push(<mark key={at}>{text.slice(at, at + needle.length)}</mark>);
    from = at + needle.length;
    at = lower.indexOf(needle, from);
  }
  if (from < text.length) parts.push(text.slice(from));
  return parts;
}

function isHeading(b) {
  return b.block_type === 'header' || (b.raw_text && b.raw_text.length < 90 && b.raw_text === b.raw_text.toUpperCase() && /[A-Z]/.test(b.raw_text));
}

export default function CanonicalViewer({
  contractDetail, loading, error = null, onRetry, highlightedBlockId, amendmentData, amendmentError, onCompareAmendment, onDeleteContract, onAsk,
}) {
  const [mode, setMode] = useState('pages'); // 'pages' | 'compare'
  const [comparing, setComparing] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [query, setQuery] = useState('');
  const [currentPage, setCurrentPage] = useState(1);
  const scrollRef = useRef(null);

  const doc = contractDetail?.document;
  const intel = contractDetail?.intelligence;

  // Bring the cited passage into view when arriving from a citation.
  useEffect(() => {
    if (!highlightedBlockId || !doc || mode !== 'pages') return undefined;
    const id = requestAnimationFrame(() => {
      document.getElementById(`block-${highlightedBlockId}`)?.scrollIntoView({ behavior: scrollBehavior(), block: 'center' });
    });
    return () => cancelAnimationFrame(id);
  }, [highlightedBlockId, doc, mode]);

  // Track which page is on screen, for the page indicator.
  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !doc || mode !== 'pages') return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.filter((e) => e.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
        if (visible) setCurrentPage(Number(visible.target.dataset.page));
      },
      { root, threshold: [0.15, 0.5] },
    );
    root.querySelectorAll('[data-page]').forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [doc, mode, query]);

  const needle = query.trim();
  const pages = useMemo(() => {
    if (!doc) return [];
    const n = needle.toLowerCase();
    return doc.pages
      .map((p) => ({
        ...p,
        shown: n ? p.blocks.filter((b) => (b.raw_text || '').toLowerCase().includes(n) || (b.section_title || '').toLowerCase().includes(n)) : p.blocks,
      }))
      .filter((p) => !n || p.shown.length > 0);
  }, [doc, needle]);
  const matchCount = needle ? pages.reduce((sum, p) => sum + p.shown.length, 0) : 0;

  if (!contractDetail) {
    return (
      <div className="reader__empty">
        {error ? (
          <>
            <FileText size={22} />
            <p role="alert">{error}</p>
            {onRetry && <button className="btn btn--ghost btn--sm" onClick={onRetry}>Try again</button>}
          </>
        ) : loading ? (
          <><Loader2 size={22} className="spin" /><p>Opening the contract…</p></>
        ) : (
          <>
            <span className="orb orb--lg" aria-hidden="true" />
            <h2 className="display">Pick a contract to read.</h2>
            <p>Choose one from the list, or add a PDF. You will see its text page by page, with every clause addressable.</p>
          </>
        )}
      </div>
    );
  }

  const amendment = isAmendmentName(`${doc.filename} ${intel?.contract_type?.normalized_value || ''}`);
  const facts = [
    { icon: Scale, label: 'Governing law', value: intel?.governing_law?.normalized_value },
    { icon: Banknote, label: 'Payment terms', value: intel?.payment_terms?.raw_value },
    { icon: CalendarDays, label: 'Effective date', value: intel?.effective_date?.normalized_value },
    { icon: Users, label: 'Parties', value: intel?.parties?.map((p) => p.name).join(', ') },
  ];

  const compare = async () => {
    setComparing(true);
    await onCompareAmendment(doc.document_id);
    setComparing(false);
    setMode('compare');
  };

  const jumpTo = (pageNumber) => {
    document.getElementById(`page-${pageNumber}`)?.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
  };

  return (
    <div className="reader">
      <motion.header className="reader__head glass" initial={{ opacity: 0, y: -8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4, ease: EASE }}>
        <div className="reader__id">
          <span className="reader__icon"><FileText size={18} /></span>
          <div className="reader__titles">
            <h2 className="truncate" title={doc.filename}>{prettyName(doc.filename)}</h2>
            <p>
              <span className="badge badge--accent">{intel?.contract_type?.raw_value || 'Agreement'}</span>
              <span>{doc.page_count} {doc.page_count === 1 ? 'page' : 'pages'}</span>
              {amendment && <span className="badge badge--warning">amendment</span>}
            </p>
          </div>
        </div>
        <div className="reader__actions">
          {mode === 'compare' ? (
            <button className="btn btn--ghost btn--sm" onClick={() => setMode('pages')}><ArrowLeft size={14} /> Back to pages</button>
          ) : (
            <button className="btn btn--ghost btn--sm" onClick={compare} disabled={comparing} title="Compare this contract with its amendment or original">
              {comparing ? <Loader2 size={14} className="spin" /> : <GitCompareArrows size={14} />} Compare versions
            </button>
          )}
          {onAsk && (
            <button className="btn btn--primary btn--sm" onClick={() => onAsk(doc.document_id)}>
              <MessagesSquare size={14} /> Ask about this
            </button>
          )}
          {onDeleteContract && (
            <button className="icon-btn icon-btn--danger" onClick={() => onDeleteContract(doc.document_id)} title="Remove this contract" aria-label="Remove this contract">
              <Trash2 size={15} />
            </button>
          )}
        </div>
      </motion.header>

      {mode === 'compare' ? (
        <div className="reader__scroll">
          <div className="reader__compare">
            {amendmentData ? (
              <AmendmentDiff data={amendmentData} />
            ) : (
              <div className="reader__empty">
                <GitCompareArrows size={24} />
                <p>{amendmentError || 'No comparison is available for this contract.'}</p>
              </div>
            )}
          </div>
        </div>
      ) : (
        <>
          <div className="reader__facts">
            {facts.map((f) => {
              const Icon = f.icon;
              return (
                <div key={f.label} className="fact" data-empty={!f.value}>
                  <Icon size={14} />
                  <span className="fact__label">{f.label}</span>
                  <span className="fact__value truncate" title={f.value || undefined}>{f.value || 'Not found'}</span>
                </div>
              );
            })}
          </div>

          <div className="reader__tools">
            <div className="field reader__find">
              <Search size={14} />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find in this contract…" aria-label="Find in this contract" />
              {needle && <span className="mono reader__count">{matchCount} {matchCount === 1 ? 'match' : 'matches'}</span>}
            </div>
            <label className="reader__page mono">
              Page
              <select value={currentPage} onChange={(e) => jumpTo(Number(e.target.value))} aria-label="Jump to page">
                {doc.pages.map((p) => <option key={p.page_number} value={p.page_number}>{p.page_number}</option>)}
              </select>
              of {doc.page_count}
            </label>
            <div className="reader__zoom">
              <button className="icon-btn" onClick={() => setZoom((z) => Math.max(80, z - 10))} title="Smaller text" aria-label="Smaller text"><ZoomOut size={15} /></button>
              <span className="mono">{zoom}%</span>
              <button className="icon-btn" onClick={() => setZoom((z) => Math.min(140, z + 10))} title="Larger text" aria-label="Larger text"><ZoomIn size={15} /></button>
            </div>
          </div>

          <div className="reader__scroll" ref={scrollRef}>
            <div className="reader__pages" style={{ '--zoom': zoom / 100 }}>
              {pages.map((page) => (
                <article key={page.page_number} id={`page-${page.page_number}`} data-page={page.page_number} className="sheet">
                  <header className="sheet__head mono">
                    <span>Page {page.page_number}</span>
                    <span>{prettyName(doc.filename)}</span>
                  </header>
                  {page.shown.map((b, bi) => {
                    const hit = highlightedBlockId === b.block_id;
                    // Label a section once, where it starts, not on every paragraph in it.
                    const prev = page.shown[bi - 1];
                    const newSection = b.section_number && (!prev || prev.section_number !== b.section_number);
                    const sectionMark = /^\d/.test(String(b.section_number || '')) ? '§' : '';
                    return (
                      <div key={b.block_id} id={`block-${b.block_id}`} className="block" data-hit={hit} data-heading={isHeading(b)} data-highlighted={hit ? 'true' : undefined}>
                        {newSection && <span className="block__section mono">{sectionMark}{b.section_number}{b.section_title ? ` ${b.section_title}` : ''}</span>}
                        <p><Highlighted text={b.raw_text || ''} query={needle} /></p>
                        <span className="block__id mono" aria-hidden="true">
                          {b.block_id}{b.bbox ? ` · ${[b.bbox.x0, b.bbox.y0, b.bbox.x1, b.bbox.y1].map((v) => Math.round(v)).join(', ')}` : ''}
                        </span>
                      </div>
                    );
                  })}
                  {page.shown.length === 0 && <p className="sheet__blank muted">No text on this page.</p>}
                </article>
              ))}
              {needle && pages.length === 0 && (
                <div className="reader__empty"><Search size={22} /><p>Nothing in this contract matches “{needle}”.</p></div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

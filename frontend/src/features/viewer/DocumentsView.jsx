import { useState } from 'react';
import { motion } from 'motion/react';
import { Search, FileText, PanelLeft } from 'lucide-react';
import CanonicalViewer from './CanonicalViewer';
import ContractUploadZone from '../../components/chat/ContractUploadZone';
import { isAmendmentName, prettyName } from '../../lib/ui';

/** Documents area: the contract list on the left, the reader on the right. */
export default function DocumentsView({
  contracts, selectedDocId, onSelectDoc, contractDetail, detailError = null, onRetryDetail, highlightedBlockId,
  amendmentData, amendmentError, onCompareAmendment, onDeleteContract, onUploadSuccess, onAsk, canEdit = false,
}) {
  const [filter, setFilter] = useState('');
  const [listOpen, setListOpen] = useState(false);
  const q = filter.trim().toLowerCase();
  const shown = contracts.filter((c) => !q || `${c.filename} ${c.contract_type || ''} ${(c.parties || []).join(' ')}`.toLowerCase().includes(q));

  return (
    <div className="docs" data-list-open={listOpen}>
      <aside className="docs__list glass" aria-label="Contracts">
        <div className="docs__list-head">
          <div className="field">
            <Search size={14} />
            <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter contracts…" aria-label="Filter contracts" />
          </div>
        </div>
        <div className="docs__items">
          {shown.map((c) => {
            const selected = selectedDocId === c.document_id;
            return (
              <button
                key={c.document_id}
                className="docitem"
                data-selected={selected}
                onClick={() => {
                  onSelectDoc(c.document_id);
                  setListOpen(false);
                }}
              >
                {selected && <motion.span layoutId="doc-active" className="docitem__active" transition={{ type: 'spring', stiffness: 420, damping: 36 }} />}
                <span className="docitem__icon"><FileText size={15} /></span>
                <span className="docitem__text">
                  <span className="docitem__name truncate">{prettyName(c.filename)}</span>
                  <span className="docitem__meta truncate">{c.contract_type || 'Contract'} · {c.page_count} pages</span>
                </span>
                {isAmendmentName(`${c.filename} ${c.contract_type || ''}`) && <span className="badge badge--warning">amends</span>}
              </button>
            );
          })}
          {contracts.length === 0 && <p className="docs__empty muted">No contracts yet.{canEdit ? ' Add one below.' : ''}</p>}
          {contracts.length > 0 && shown.length === 0 && <p className="docs__empty muted">Nothing matches “{filter}”.</p>}
        </div>
        {canEdit && (
          <div className="docs__list-foot">
            <ContractUploadZone onUploadSuccess={onUploadSuccess} variant="compact" />
          </div>
        )}
      </aside>

      <section className="docs__reader">
        <button className="btn btn--ghost btn--sm docs__toggle" onClick={() => setListOpen(!listOpen)}>
          <PanelLeft size={14} /> Contracts
        </button>
        <CanonicalViewer
          key={selectedDocId || 'none'}
          contractDetail={contractDetail}
          loading={Boolean(selectedDocId) && !contractDetail}
          error={contractDetail ? null : detailError}
          onRetry={onRetryDetail}
          highlightedBlockId={highlightedBlockId}
          amendmentData={amendmentData}
          amendmentError={amendmentError}
          onCompareAmendment={onCompareAmendment}
          onDeleteContract={canEdit ? onDeleteContract : null}
          onAsk={onAsk}
        />
      </section>
    </div>
  );
}

import { ArrowRight, GitCompareArrows } from 'lucide-react';
import { prettyName } from '../../lib/ui';

const TYPE_TONE = { ADDED: 'success', REMOVED: 'danger', DELETED: 'danger' };

/** Before/after view of what an amendment changed, clause by clause. */
export default function AmendmentDiff({ data, compact = false }) {
  if (!data) return null;
  const changes = data.changes || [];
  const impacts = data.business_impact_items || [];

  return (
    <section className="diff card" data-compact={compact}>
      <header className="diff__head">
        <span className="diff__icon"><GitCompareArrows size={17} /></span>
        <div className="diff__titles">
          <span className="eyebrow">Amendment comparison</span>
          <h3>
            <span className="truncate">{prettyName(data.amendment_filename) || 'Amendment'}</span>
            <ArrowRight size={14} />
            <span className="truncate">{prettyName(data.parent_filename) || 'Original agreement'}</span>
          </h3>
        </div>
        <span className="badge">{changes.length} change{changes.length === 1 ? '' : 's'}</span>
      </header>

      {impacts.length > 0 && (
        <ul className="diff__impacts">
          {impacts.map((item, i) => (
            <li key={i}><ArrowRight size={13} /> <span>{item}</span></li>
          ))}
        </ul>
      )}

      <div className="diff__list">
        {changes.map((ch, i) => (
          <article key={i} className="diff__item">
            <div className="diff__item-head">
              <h4>{ch.section_number ? `§${ch.section_number} ` : ''}{ch.section_title || 'Clause'}</h4>
              {ch.change_type && <span className={`badge badge--${TYPE_TONE[ch.change_type] || 'warning'}`}>{String(ch.change_type).replaceAll('_', ' ').toLowerCase()}</span>}
            </div>
            <div className="diff__cols">
              <div className="diff__col diff__col--before">
                <span className="eyebrow">Before</span>
                <p>{ch.before_text || 'No earlier wording on record.'}</p>
              </div>
              <div className="diff__col diff__col--after">
                <span className="eyebrow">After</span>
                <p>{ch.after_text || 'Removed.'}</p>
              </div>
            </div>
            {ch.impact_summary && <p className="diff__impact"><strong>Effect:</strong> {ch.impact_summary}</p>}
          </article>
        ))}
        {changes.length === 0 && <p className="muted">No clause-level changes were detected.</p>}
      </div>
    </section>
  );
}

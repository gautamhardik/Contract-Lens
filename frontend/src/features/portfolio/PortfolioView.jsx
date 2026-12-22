import { useMemo, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  FileText, ListChecks, CalendarClock, ShieldAlert, Globe2, Banknote, Users, ArrowUpRight, ChevronDown, Lightbulb, Search,
} from 'lucide-react';
import { CountUp, EASE, isAmendmentName, prettyName, riseIn, spotlightMove, stagger } from '../../lib/ui';

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'risks', label: 'Risks' },
  { id: 'contracts', label: 'Contracts' },
];

/**
 * Counts by category as sorted horizontal bars: one colour (the values are the same
 * measure), the number written next to each bar, long tails folded into "Other".
 */
function BarList({ data, max = 7 }) {
  const rows = useMemo(() => {
    const sorted = Object.entries(data || {}).sort((a, b) => b[1] - a[1]);
    if (sorted.length <= max) return sorted;
    const rest = sorted.slice(max - 1).reduce((sum, [, n]) => sum + n, 0);
    return [...sorted.slice(0, max - 1), ['Other', rest]];
  }, [data, max]);
  const top = Math.max(1, ...rows.map(([, n]) => n));
  const total = rows.reduce((sum, [, n]) => sum + n, 0) || 1;

  if (rows.length === 0) return <p className="muted">Nothing to show yet.</p>;
  return (
    <ul className="bars">
      {rows.map(([label, n], i) => (
        <li key={label} className="bars__row" title={`${label}: ${n} of ${total} contracts (${Math.round((n / total) * 100)}%)`}>
          <span className="bars__label truncate">{label}</span>
          <span className="bars__track">
            <motion.span
              className="bars__fill"
              initial={{ width: 0 }}
              whileInView={{ width: `${(n / top) * 100}%` }}
              viewport={{ once: true }}
              transition={{ duration: 0.9, delay: i * 0.05, ease: EASE }}
            />
          </span>
          <span className="bars__value mono">{n}</span>
        </li>
      ))}
    </ul>
  );
}

function riskLevel(score) {
  if (score >= 70) return { tone: 'danger', label: 'High' };
  if (score >= 40) return { tone: 'warning', label: 'Elevated' };
  return { tone: 'success', label: 'Low' };
}

function ScoreRing({ score }) {
  const level = riskLevel(score);
  const r = 22;
  const c = 2 * Math.PI * r;
  return (
    <span className={`ring ring--${level.tone}`} role="img" aria-label={`Risk score ${Math.round(score)} of 100, ${level.label}`}>
      <svg viewBox="0 0 56 56" width="56" height="56">
        <circle cx="28" cy="28" r={r} className="ring__track" />
        <motion.circle
          cx="28" cy="28" r={r} className="ring__value"
          strokeDasharray={c}
          initial={{ strokeDashoffset: c }}
          whileInView={{ strokeDashoffset: c * (1 - Math.min(100, score) / 100) }}
          viewport={{ once: true }}
          transition={{ duration: 1.1, ease: EASE }}
        />
      </svg>
      <span className="ring__num mono">{Math.round(score)}</span>
    </span>
  );
}

function RiskCard({ report, onOpenContract }) {
  const [open, setOpen] = useState(false);
  const level = riskLevel(report.risk_score);
  return (
    <motion.article className="risk card" variants={riseIn}>
      <button className="risk__head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <ScoreRing score={report.risk_score} />
        <span className="risk__titles">
          <span className="risk__name truncate">{prettyName(report.filename)}</span>
          <span className="risk__meta">
            <span className={`badge badge--${level.tone}`}>{level.label} risk</span>
            {report.total_signals} signal{report.total_signals === 1 ? '' : 's'}
          </span>
        </span>
        <ChevronDown size={17} className="risk__chev" data-open={open} />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div className="risk__body" initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.34, ease: EASE }}>
            {report.signals.map((sig) => (
              <div key={sig.signal_id || sig.title} className="signal">
                <div className="signal__head">
                  <h4>{sig.title}</h4>
                  <span className={`badge badge--${sig.severity === 'HIGH' ? 'danger' : sig.severity === 'MEDIUM' ? 'warning' : 'success'}`}>{String(sig.severity || '').toLowerCase()}</span>
                </div>
                <p>{sig.description}</p>
                {sig.recommendation && <p className="signal__tip"><Lightbulb size={13} /> {sig.recommendation}</p>}
                <button className="btn btn--ghost btn--sm" onClick={() => onOpenContract(report.document_id, sig.evidence?.block_id || null)}>
                  {sig.evidence?.page_number ? `Read the clause · page ${sig.evidence.page_number}` : 'Open the contract'} <ArrowUpRight size={13} />
                </button>
              </div>
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </motion.article>
  );
}

export default function PortfolioView({ portfolioData, riskData, contracts, onOpenContract }) {
  const [tab, setTab] = useState('overview');
  const [filter, setFilter] = useState('');
  const reports = useMemo(() => [...(riskData?.contract_reports || [])].sort((a, b) => b.risk_score - a.risk_score), [riskData]);
  const totalSignals = reports.reduce((sum, r) => sum + (r.total_signals || 0), 0);
  const counts = { risks: totalSignals, contracts: contracts?.length || 0 };

  const kpis = [
    { label: 'Contracts', value: portfolioData?.total_contracts || 0, note: `${Number(portfolioData?.total_pages || 0).toLocaleString()} pages`, icon: FileText },
    { label: 'Obligations', value: portfolioData?.total_obligations || 0, note: 'who must do what', icon: ListChecks },
    { label: 'Milestones', value: portfolioData?.total_events || 0, note: 'dates and notice windows', icon: CalendarClock },
    { label: 'Higher-risk contracts', value: riskData?.high_risk_contracts || 0, note: `${totalSignals} signals in total`, icon: ShieldAlert, tone: 'danger' },
  ];

  const q = filter.trim().toLowerCase();
  const shownContracts = (contracts || []).filter((c) => !q || `${c.filename} ${c.contract_type || ''} ${(c.parties || []).join(' ')} ${c.governing_law || ''}`.toLowerCase().includes(q));
  const parties = (portfolioData?.counterparties || []).slice(0, 14);
  const milestones = portfolioData?.upcoming_milestones || [];

  return (
    <div className="portfolio">
      <div className="portfolio__inner">
        <div className="segmented" role="tablist" aria-label="Portfolio sections">
          {TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={tab === t.id} className="segmented__item" data-active={tab === t.id} onClick={() => setTab(t.id)}>
              {tab === t.id && <motion.span layoutId="segmented-pill" className="segmented__pill" transition={{ type: 'spring', stiffness: 420, damping: 34 }} />}
              <span>{t.label}</span>
              {counts[t.id] != null && <span className="segmented__count mono">{counts[t.id]}</span>}
            </button>
          ))}
        </div>

        <AnimatePresence mode="wait" initial={false}>
          <motion.div key={tab} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -6 }} transition={{ duration: 0.26, ease: EASE }}>
            {tab === 'overview' && (
              <motion.div className="overview" variants={stagger(0.06)} initial="hidden" animate="show">
                <div className="kpis">
                  {kpis.map((k) => {
                    const Icon = k.icon;
                    return (
                      <motion.div key={k.label} className="kpi card spotlight" data-tone={k.tone} variants={riseIn} onMouseMove={spotlightMove}>
                        <span className="kpi__label"><Icon size={14} /> {k.label}</span>
                        <CountUp value={k.value} className="kpi__value display" />
                        <span className="kpi__note">{k.note}</span>
                      </motion.div>
                    );
                  })}
                </div>

                <div className="charts">
                  <motion.section className="panel card" variants={riseIn}>
                    <h3><Globe2 size={15} /> Governing law</h3>
                    <p className="panel__sub">Contracts by the law that governs them</p>
                    <BarList data={portfolioData?.governing_laws} />
                  </motion.section>
                  <motion.section className="panel card" variants={riseIn}>
                    <h3><Banknote size={15} /> Payment terms</h3>
                    <p className="panel__sub">Contracts by how long invoices have to be paid</p>
                    <BarList data={portfolioData?.payment_terms} />
                  </motion.section>
                </div>

                {milestones.length > 0 && (
                  <motion.section className="panel card" variants={riseIn}>
                    <h3><CalendarClock size={15} /> Coming up</h3>
                    <p className="panel__sub">Dated milestones in the next 180 days</p>
                    <ul className="milestones">
                      {milestones.slice(0, 8).map((m) => (
                        <li key={m.event_id}>
                          <span className="milestones__when mono">{m.days_until != null ? `in ${m.days_until} d` : m.due_date || m.date_or_trigger}</span>
                          <span className="milestones__what">
                            <strong>{m.title}</strong>
                            <span className="truncate">{prettyName(m.filename)}{m.due_date ? ` · ${m.due_date}` : ''}</span>
                          </span>
                          <button className="icon-btn" onClick={() => onOpenContract(m.document_id, m.evidence?.block_id || null)} title="Read the clause" aria-label={`Open ${m.title}`}><ArrowUpRight size={15} /></button>
                        </li>
                      ))}
                    </ul>
                  </motion.section>
                )}

                {parties.length > 0 && (
                  <motion.section className="panel card" variants={riseIn}>
                    <h3><Users size={15} /> Counterparties</h3>
                    <p className="panel__sub">Who these agreements are with. Select one to open its contract.</p>
                    <div className="parties">
                      {parties.map((p) => (
                        <button key={p.name} className="party" onClick={() => p.contract_ids?.[0] && onOpenContract(p.contract_ids[0])} title={`${p.contract_count} contract${p.contract_count === 1 ? '' : 's'}`}>
                          <span className="truncate">{p.name}</span>
                          <span className="party__count mono">{p.contract_count}</span>
                        </button>
                      ))}
                    </div>
                  </motion.section>
                )}
              </motion.div>
            )}

            {tab === 'risks' && (
              <motion.div className="risks" variants={stagger(0.05)} initial="hidden" animate="show">
                <p className="portfolio__lead">
                  Clauses worth a second look, found by rule-based checks: automatic renewals, short payment or cure periods, one-sided exit rights.
                  A score is a prompt to read the clause, not a legal opinion.
                </p>
                {reports.length > 0
                  ? reports.map((rep) => <RiskCard key={rep.document_id} report={rep} onOpenContract={onOpenContract} />)
                  : <div className="reader__empty"><ShieldAlert size={22} /><p>No risk signals were found in the loaded contracts.</p></div>}
              </motion.div>
            )}

            {tab === 'contracts' && (
              <div className="registry">
                <div className="field registry__find">
                  <Search size={14} />
                  <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by name, party, type or law…" aria-label="Filter contracts" />
                </div>
                <motion.div className="registry__grid" variants={stagger(0.03)} initial="hidden" animate="show">
                  {shownContracts.map((c) => (
                    <motion.button key={c.document_id} className="regcard card card--interactive spotlight" variants={riseIn} onMouseMove={spotlightMove} onClick={() => onOpenContract(c.document_id)}>
                      <span className="regcard__top">
                        <span className="badge badge--accent truncate">{c.contract_type || 'Contract'}</span>
                        {isAmendmentName(`${c.filename} ${c.contract_type || ''}`) && <span className="badge badge--warning">amends</span>}
                        <span className="regcard__pages mono">{c.page_count} p</span>
                      </span>
                      <span className="regcard__name">{prettyName(c.filename)}</span>
                      <span className="regcard__facts">
                        <span><Users size={12} /> <span className="truncate">{c.parties?.join(', ') || 'Parties not identified'}</span></span>
                        <span><Globe2 size={12} /> <span className="truncate">{c.governing_law || 'Law not specified'}</span></span>
                        <span><Banknote size={12} /> <span className="truncate">{c.payment_terms || 'Payment terms not specified'}</span></span>
                      </span>
                      <span className="regcard__open">Open <ArrowUpRight size={13} /></span>
                    </motion.button>
                  ))}
                </motion.div>
                {shownContracts.length === 0 && <div className="reader__empty"><Search size={22} /><p>{contracts?.length ? `Nothing matches “${filter}”.` : 'No contracts yet.'}</p></div>}
              </div>
            )}
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  );
}

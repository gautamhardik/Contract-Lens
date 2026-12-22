import { useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { ChevronRight, Search, FileText, GitCompareArrows, Layers, Waypoints } from 'lucide-react';
import { EASE } from '../../lib/ui';

const ICONS = {
  search_contract_evidence: Search,
  get_contract_details: FileText,
  get_contract_timeline: FileText,
  compare_contract_amendments: GitCompareArrows,
  query_contract_graph: Waypoints,
};

const fmtMs = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms || 0)} ms`);

/** "How I got this": the tool calls behind an answer, collapsed by default. */
export default function AgentTraceTimeline({ trace }) {
  const [open, setOpen] = useState(false);
  const steps = trace?.steps || [];
  if (steps.length === 0) return null;

  return (
    <div className="trace">
      <button type="button" className="trace__toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
        <ChevronRight size={13} className="trace__chev" data-open={open} />
        {steps.length} step{steps.length > 1 ? 's' : ''} · {fmtMs(trace.total_latency_ms)}
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.ol
            className="trace__list"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.3, ease: EASE }}
          >
            {steps.map((step, i) => {
              const name = step.tool_call?.tool_name || 'step';
              const Icon = ICONS[name] || Layers;
              return (
                <li key={i} className="trace__step">
                  <span className="trace__icon"><Icon size={12} /></span>
                  <span className="trace__body">
                    <span className="trace__summary">{step.action_summary || name.replaceAll('_', ' ')}</span>
                    <span className="trace__name mono">{name}</span>
                  </span>
                  <span className="trace__ms mono">{fmtMs(step.result?.latency_ms)}</span>
                </li>
              );
            })}
          </motion.ol>
        )}
      </AnimatePresence>
    </div>
  );
}

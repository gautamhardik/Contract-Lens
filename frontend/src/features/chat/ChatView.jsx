import { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { Copy, Check, Scale, Clock, ShieldAlert, GitCompareArrows, ShieldCheck, ShieldQuestion, CircleSlash, Quote, AlertTriangle, ArrowUpRight } from 'lucide-react';
import Composer from '../../components/chat/Composer';
import Citation from '../../components/evidence/Citation';
import AgentStatus from '../../components/chat/AgentStatus';
import AgentTraceTimeline from '../../components/chat/AgentTraceTimeline';
import EvidencePanel from '../../components/evidence/EvidencePanel';
import AmendmentIntelligenceCard from '../../components/amendments/AmendmentIntelligenceCard';
import { BrandMark } from '../../components/common/Brand';
import ContractUploadZone from '../../components/chat/ContractUploadZone';
import { EASE, prettyName, riseIn, spotlightMove, stagger, scrollBehavior } from '../../lib/ui';
import { renderMarkdown } from './renderMarkdown';

// `across` is asked when several contracts are loaded and none is selected: a table over all
// of them. The plain wording is about one contract and would make the app pick one.
const STARTERS = [
  { icon: Scale, label: 'Overview', prompt: 'What is the contract about and what are its key terms?', across: 'Compare the type, parties and governing law across all contracts', hint: 'Parties, scope and structure' },
  { icon: Clock, label: 'Payment and deadlines', prompt: 'What are the payment terms, billing terms, and key deadlines?', across: 'Compare payment terms and effective dates across all contracts', hint: 'Invoices, due dates, penalties' },
  { icon: ShieldAlert, label: 'Risks', prompt: 'What operational risks, notice windows, and liabilities should I review?', across: 'Compare renewal and termination without cause across all contracts', hint: 'Renewals, notice windows, liability' },
  { icon: GitCompareArrows, label: 'Amendments', prompt: 'What changed in the latest amendment or superseding agreement?', hint: 'Before and after, clause by clause' },
];

const FOLLOW_UPS = [
  { label: 'Governing law', query: 'Which law governs this contract, and where are disputes heard?', across: 'Compare governing law across all contracts' },
  { label: 'Renewal and notice', query: 'Does this contract renew, and how much notice stops it?', across: 'Compare renewal across all contracts' },
  { label: 'Payment terms', query: 'What are the payment terms, late charges and invoice rules?', across: 'Compare payment terms across all contracts' },
  { label: 'Termination rights', query: 'What are the termination rights, convenience clauses, and cure periods?', across: 'Compare termination without cause across all contracts' },
];

// Re-ask the last question in another form (the server pairs a short follow-up like
// "Make that a table" with the previous question; no extra model call is made for it).
const REFORMATS = [
  { label: 'Table', query: 'Make that a table' },
  { label: 'Summary', query: 'Summarize that' },
  { label: 'Q&A', query: 'Turn that into a Q&A' },
  { label: 'Plain English', query: 'Explain that in plain English' },
  { label: 'Checklist', query: 'Turn that into a checklist' },
  { label: 'Memo', query: 'Write that up as a legal memo' },
  { label: 'Report', query: 'Write that up as a report' },
  { label: 'Email', query: 'Draft that as an email' },
];

/**
 * How far an answer can be trusted, in plain words.
 * "Checked" appears only when the server confirms every statement was checked against
 * the cited clauses. Quoted-only and table answers say what they are instead.
 */
function trustLabel(msg) {
  if (msg.pending && msg.draft) {
    return { tone: 'muted', icon: Clock, label: msg.draft === 'checking' ? 'Checking against the clauses…' : 'Draft · not checked yet',
      title: 'This text is still being checked against the contract. It may change or be withdrawn.' };
  }
  if (!msg.grounding_status) return null;
  const s = String(msg.grounding_status).toLowerCase();
  if (s === 'stopped') return { tone: 'muted', icon: CircleSlash, label: msg.draft ? 'Stopped · not checked' : 'Stopped' };
  if (s === 'error') return { tone: 'danger', icon: AlertTriangle, label: 'Error' };
  // Without a working language model the answer is a set of verbatim quotes: accurate
  // quotes, but nothing checked that they answer the question.
  const extractive = msg.answer_mode === 'fallback' || msg.answer_mode === 'offline';
  if (extractive && (s === 'supported' || s === 'partially_supported')) {
    return {
      tone: 'warning', icon: Quote,
      label: `Quoted from the contract · relevance not checked${msg.answer_mode === 'fallback' ? ' · language model offline' : ''}`,
      title: msg.answer_mode === 'fallback'
        ? 'The language model was unavailable; this answer quotes the contract text directly.'
        : 'No language model is configured; this answer quotes the contract text directly.',
    };
  }
  if (msg.answer_mode === 'assistant') return null; // small talk: nothing to check
  // Comparison tables are assembled from extracted fields; nothing in them was checked.
  if (msg.answer_mode === 'structured') return { tone: 'warning', icon: ShieldQuestion, label: 'Built from extracted fields · not checked' };
  if (s === 'supported' && msg.verified === true) return { tone: 'success', icon: ShieldCheck, label: 'Checked against the cited clauses' };
  // Surface facts matched the clauses, but the meaning check could not run (model busy,
  // time budget used up): say exactly that, not "checked".
  if (s === 'supported' && msg.meaning_checked === false) {
    return { tone: 'warning', icon: ShieldQuestion, label: 'Facts match the clauses · meaning not checked',
      title: 'Names, numbers and negations were found in the cited clauses, but the second check of what the answer means could not run.' };
  }
  const map = {
    supported: { tone: 'warning', icon: ShieldQuestion, label: 'Not checked' },
    partially_supported: { tone: 'warning', icon: ShieldQuestion, label: 'Partly checked' },
    insufficient_evidence: { tone: 'warning', icon: CircleSlash, label: 'Not found in the contracts' },
    general_knowledge: { tone: 'warning', icon: ShieldQuestion, label: 'General definition, not from your contracts' },
    unsupported: { tone: 'danger', icon: ShieldQuestion, label: 'Could not be confirmed' },
    contradicted: { tone: 'danger', icon: AlertTriangle, label: 'Contradicted by the contract' },
  };
  return map[s] || { tone: 'muted', icon: ShieldQuestion, label: s.replaceAll('_', ' ') };
}

function AgentMessage({ msg, isLast, queryLoading, contracts, activeCitation, onCite, onAsk, oneContract }) {
  const [copied, setCopied] = useState(false);
  const trust = trustLabel(msg);
  const TrustIcon = trust?.icon;
  const streaming = Boolean(msg.pending);

  const copy = () => {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(msg.content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  return (
    <motion.article className="msg msg--agent" initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.45, ease: EASE }}>
      <BrandMark className="msg__avatar" />
      <div className="msg__main">
        <header className="msg__head">
          <span className="msg__name">ContractLens</span>
          {msg.timestamp && <span className="msg__time">{msg.timestamp}</span>}
          {trust && (
            <span className={`trust trust--${trust.tone}`} title={trust.title}>
              <TrustIcon size={12} /> {trust.label}
            </span>
          )}
        </header>

        <div className="prose" data-streaming={streaming}>
          {renderMarkdown(msg.content)}
          {streaming && <span className="caret" aria-hidden="true" />}
        </div>

        {msg.structured_diff && <AmendmentIntelligenceCard diffData={msg.structured_diff} />}

        {msg.citations?.length > 0 && (
          <div className="sources">
            <span className="eyebrow">Sources · {msg.citations.length}</span>
            <motion.div className="sources__list" variants={stagger(0.04)} initial="hidden" animate="show">
              {msg.citations.map((cit, i) => (
                <motion.span key={`${cit.block_id}-${i}`} variants={riseIn}>
                  <Citation
                    citation={cit}
                    index={i}
                    onClick={onCite}
                    isActive={Boolean(activeCitation && activeCitation.block_id === cit.block_id)}
                  />
                </motion.span>
              ))}
            </motion.div>
            {new Set(msg.citations.map((c) => c.document_id)).size > 1 && (
              <span className="sources__docs muted">
                from {[...new Set(msg.citations.map((c) => c.document_id))].map((id) => prettyName(contracts.find((c) => c.document_id === id)?.filename || id)).join(', ')}
              </span>
            )}
          </div>
        )}

        {!streaming && msg.content && (
          <footer className="msg__foot">
            <button className="msg__action" onClick={copy} title="Copy the answer">
              {copied ? <><Check size={13} /> Copied</> : <><Copy size={13} /> Copy</>}
            </button>
            <AgentTraceTimeline trace={msg.trace} />
          </footer>
        )}

        {isLast && !queryLoading && !streaming && msg.citations?.length > 0 && (
          <div className="followups followups--reformat" role="group" aria-label="Show this answer in another form">
            <span className="followups__label">Reformat</span>
            {REFORMATS.map((f) => (
              <button key={f.label} className="followup followup--quiet" onClick={() => onAsk(f.query)}>
                {f.label}
              </button>
            ))}
          </div>
        )}

        {isLast && !queryLoading && !streaming && msg.grounding_status !== 'ERROR' && (
          <div className="followups">
            {FOLLOW_UPS.map((f) => (
              <button key={f.label} className="followup" onClick={() => onAsk(oneContract ? f.query : f.across)}>
                {f.label} <ArrowUpRight size={12} />
              </button>
            ))}
          </div>
        )}
      </div>
    </motion.article>
  );
}

export default function ChatView({
  chatHistory,
  queryInput,
  setQueryInput,
  queryLoading,
  agentActivityState,
  scopedContractIds,
  setScopedContractIds,
  contracts,
  onSendQuery,
  onStopQuery,
  activeEvidenceCitation,
  setActiveEvidenceCitation,
  onOpenInViewer,
  onUploadSuccess,
  waiting = false,
  canEdit = false,
}) {
  const scrollRef = useRef(null);
  const stickRef = useRef(true);
  const topRef = useRef(0);
  const empty = chatHistory.length === 0;

  // Sending a question always goes to it, wherever the reader was.
  useEffect(() => { if (queryLoading) stickRef.current = true; }, [queryLoading]);

  // Follow new text until the reader scrolls up.
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) el.scrollTo({ top: el.scrollHeight, behavior: queryLoading ? 'auto' : scrollBehavior() });
  }, [chatHistory, agentActivityState, queryLoading]);

  const oneContract = scopedContractIds.length === 1 || contracts.length === 1;
  const toggleScope = (docId) => {
    setScopedContractIds((prev) => (prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId]));
  };

  const composer = (
    <Composer
      queryInput={queryInput}
      setQueryInput={setQueryInput}
      queryLoading={queryLoading}
      scopedContractIds={scopedContractIds}
      onToggleContractScope={toggleScope}
      onClearScope={() => setScopedContractIds([])}
      contracts={contracts}
      onSend={onSendQuery}
      onStop={onStopQuery}
      autoFocus={empty}
    />
  );

  const last = chatHistory[chatHistory.length - 1];
  const showThinking = agentActivityState !== 'idle' && !(last?.role === 'agent' && last.content);

  return (
    <div className="chat" data-evidence={Boolean(activeEvidenceCitation)}>
      <div className="chat__column">
        {empty ? (
          <div className="chat__scroll">
            <motion.div className="welcome" variants={stagger(0.08, 0.05)} initial="hidden" animate="show">
              <motion.span className="orb orb--lg" variants={riseIn} aria-hidden="true" />
              <motion.h2 className="welcome__title display" variants={riseIn}>
                What do you want to <em className="gradient-text">know?</em>
              </motion.h2>
              <motion.p className="welcome__sub" variants={riseIn}>
                {contracts.length > 0
                  ? `${contracts.length} contract${contracts.length === 1 ? '' : 's'} loaded. Ask anything; answers point to the clause they came from.`
                  : waiting ? 'Waiting for the contracts to load.'
                    : canEdit ? 'Add a contract PDF to begin. Then ask anything; answers point to the clause they came from.'
                      : 'No contracts are loaded here yet.'}
              </motion.p>
              <motion.div className="welcome__composer" variants={riseIn}>{composer}</motion.div>
              {contracts.length > 0 && (
                <motion.div className="starters" variants={stagger(0.06)}>
                  {STARTERS.map((s) => {
                    const Icon = s.icon;
                    return (
                      <motion.button key={s.label} className="starter card card--interactive spotlight" variants={riseIn} onMouseMove={spotlightMove} onClick={() => onSendQuery(null, (oneContract ? s.prompt : s.across || s.prompt))}>
                        <span className="starter__icon"><Icon size={16} /></span>
                        <span className="starter__label">{s.label}</span>
                        <span className="starter__prompt">{(oneContract ? s.prompt : s.across || s.prompt)}</span>
                        <span className="starter__hint">{s.hint}</span>
                      </motion.button>
                    );
                  })}
                </motion.div>
              )}
              {canEdit && (
                <motion.div className="welcome__upload" variants={riseIn}>
                  <ContractUploadZone onUploadSuccess={onUploadSuccess} variant={contracts.length > 0 ? 'compact' : 'full'} />
                </motion.div>
              )}
            </motion.div>
          </div>
        ) : (
          <>
            <div
              className="chat__scroll"
              ref={scrollRef}
              onScroll={(e) => {
                const el = e.currentTarget;
                // A smooth scroll still on its way down is far from the end too, so only
                // moving up counts as leaving.
                if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) stickRef.current = true;
                else if (el.scrollTop < topRef.current - 2) stickRef.current = false;
                topRef.current = el.scrollTop;
              }}
            >
              <div className="thread">
                {chatHistory.map((msg, idx) => (msg.role === 'user' ? (
                  <motion.div key={idx} className="msg msg--user" initial={{ opacity: 0, y: 12, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} transition={{ duration: 0.35, ease: EASE }}>
                    <div className="msg__bubble">
                      {msg.scoped_contracts?.length > 0 && (
                        <div className="msg__scope">
                          {msg.scoped_contracts.map((id) => (
                            <span key={id} className="badge badge--accent truncate">{prettyName(contracts.find((c) => c.document_id === id)?.filename || id)}</span>
                          ))}
                        </div>
                      )}
                      {msg.content}
                    </div>
                  </motion.div>
                ) : (
                  <AgentMessage
                    key={idx}
                    msg={msg}
                    isLast={idx === chatHistory.length - 1}
                    queryLoading={queryLoading}
                    contracts={contracts}
                    activeCitation={activeEvidenceCitation}
                    onCite={setActiveEvidenceCitation}
                    oneContract={oneContract}
                    onAsk={(q) => onSendQuery(null, q)}
                  />
                )))}
                {showThinking && <AgentStatus state={agentActivityState} />}
              </div>
            </div>
            <div className="chat__dock">{composer}</div>
          </>
        )}
      </div>

      <EvidencePanel
        citation={activeEvidenceCitation}
        contracts={contracts}
        onClose={() => setActiveEvidenceCitation(null)}
        onOpenInViewer={onOpenInViewer}
      />
    </div>
  );
}

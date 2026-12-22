const LABELS = {
  reading: 'Reading your question',
  understanding: 'Reading your question',
  planning: 'Planning the search',
  investigating: 'Searching the contracts',
  comparing: 'Comparing versions',
  obligations: 'Collecting obligations',
  verifying: 'Checking the answer against the clauses',
  verified: 'Checked against the cited clauses',
  unverified: 'Could not confirm every statement',
};

/** Live status while an answer is being prepared: a turning lens and what it is doing. */
export default function AgentStatus({ state = 'investigating' }) {
  // Unknown states are tool labels sent by the server, e.g. "Searching termination clauses".
  const text = LABELS[state] || String(state).replace(/\.+$/, '');
  return (
    <div className="thinking" role="status" aria-live="polite">
      <span className="orb orb--sm" aria-hidden="true" />
      <span className="thinking__text">{text}</span>
    </div>
  );
}
